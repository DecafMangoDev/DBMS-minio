import csv
import io
import os
import re
from datetime import datetime, timezone
from urllib.parse import quote, unquote
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, g, request


BUCKET = "docvault"
PDF_TYPE = "application/pdf"
URL_TTL = 3600
API_KEY = re.compile(r"[A-Za-z0-9_-]+")
API_PREFIX = "/api/v1"


def s3_client(endpoint):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.getenv("MINIO_ROOT_USER", "minioadmin"),
        aws_secret_access_key=os.getenv("MINIO_ROOT_PASSWORD", "minioadmin"),
        region_name=os.getenv("S3_REGION", "ru-central1"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def originals_prefix(owner):
    return f"docs/{owner}/originals/"


def create_app():
    app = Flask(__name__)
    endpoint = os.getenv("S3_ENDPOINT", "http://localhost:9000")
    public_endpoint = os.getenv("S3_PUBLIC_ENDPOINT", endpoint)
    s3 = s3_client(endpoint)
    signer = s3_client(public_endpoint) if public_endpoint != endpoint else s3

    def objects(**kwargs):
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=BUCKET, **kwargs):
            yield from page.get("Contents", [])

    @app.before_request
    def authenticate():
        if request.path.startswith(f"{API_PREFIX}/"):
            key = request.headers.get("X-API-Key", "")
            if not API_KEY.fullmatch(key):
                return {"error": "UNAUTHORIZED"}, 401
            g.owner = key

    @app.errorhandler(BotoCoreError)
    @app.errorhandler(ClientError)
    def storage_error(error):
        app.logger.error("S3 request failed: %s", error)
        return {"error": "STORAGE_ERROR"}, 502

    @app.post(f"{API_PREFIX}/documents")
    def upload_document():
        file = request.files.get("file")
        if file is None:
            return {"error": "FILE_REQUIRED"}, 400
        filename = file.filename or ""
        if file.mimetype != PDF_TYPE or not filename.lower().endswith(".pdf"):
            return {"error": "UNSUPPORTED_FORMAT"}, 415

        doc_id = str(uuid4())
        key = f"{originals_prefix(g.owner)}{doc_id}.pdf"
        metadata = {"owner": g.owner, "filename": filename, "content-type": PDF_TYPE}
        # S3 metadata headers must be ASCII. Preserve Unicode names for API clients.
        if not filename.isascii():
            metadata.update(filename=quote(filename, safe=""), **{"filename-encoding": "percent"})
        s3.upload_fileobj(
            file.stream,
            BUCKET,
            key,
            ExtraArgs={
                "ContentType": PDF_TYPE,
                "Metadata": metadata,
                "Tagging": "type=original&visibility=private",
            },
        )
        return {"doc_id": doc_id, "filename": filename}, 201

    @app.get(f"{API_PREFIX}/documents")
    def list_documents():
        prefix = originals_prefix(g.owner)
        documents = []
        for obj in objects(Prefix=prefix):
            name = obj["Key"][len(prefix):]
            if not name.endswith(".pdf") or "/" in name:
                continue
            metadata = s3.head_object(Bucket=BUCKET, Key=obj["Key"])["Metadata"]
            filename = metadata.get("filename", name)
            if metadata.get("filename-encoding") == "percent":
                filename = unquote(filename)
            documents.append({
                "doc_id": name[:-4],
                "filename": filename,
                "size": obj["Size"],
                "uploaded_at": obj["LastModified"].isoformat(),
            })
        return {"documents": documents}

    @app.get(f"{API_PREFIX}/documents/<doc_id>/url")
    def download_url(doc_id):
        key = f"{originals_prefix(g.owner)}{doc_id}.pdf"
        try:
            obj = s3.head_object(Bucket=BUCKET, Key=key)
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return {"error": "NOT_FOUND"}, 404
            raise

        if obj["Metadata"].get("owner") != g.owner:
            return {"error": "FORBIDDEN"}, 403
        url = signer.generate_presigned_url(
            "get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=URL_TTL,
        )
        return {"url": url, "expires_in": URL_TTL}

    @app.post(f"{API_PREFIX}/analytics/rebuild")
    def rebuild_analytics():
        report_key = f"analytics/{datetime.now(timezone.utc):%Y-%m-%d}/audit_report.csv"
        report = io.StringIO(newline="")
        writer = csv.writer(report, lineterminator="\n")
        writer.writerow(("owner", "type", "size_bytes"))
        for obj in objects():
            key = obj["Key"]
            head = s3.head_object(Bucket=BUCKET, Key=key)
            tags = s3.get_object_tagging(Bucket=BUCKET, Key=key)["TagSet"]
            parts = key.split("/", 2)
            prefix_owner = parts[1] if len(parts) == 3 and parts[0] == "docs" else ""
            owner = head["Metadata"].get("owner") or prefix_owner
            kind = next((tag["Value"] for tag in tags if tag["Key"] == "type"), "")
            writer.writerow((owner, kind, head["ContentLength"]))

        s3.put_object(
            Bucket=BUCKET, Key=report_key, Body=report.getvalue().encode("utf-8"),
            ContentType="text/csv; charset=utf-8",
        )
        return {"status": "ok", "key": report_key}

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=8000)
