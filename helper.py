#!/usr/bin/env python3
"""helper {reset|check|erasure|logs|help}

  reset                 - очистить диски основного MinIO, создать бакеты и уровень COLD,
                          настроить вебхук для docs/*.pdf (требуется minio-cold)
  check <scenario>      - проверить сценарий:
                          structure versioning multipart access lifecycle
                          events resilience select api
  check all             - все сценарии разом
  erasure               - self-contained EC-тест (создаёт файл, теряет диск, сравнивает md5)
  logs <worker|minio>   - docker logs -f
"""
import os
import subprocess
import sys
import time
from uuid import uuid4


def run(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return r.stdout, r.returncode


def sh(cmd):
    return subprocess.run(cmd, shell=True).returncode


def wait_minio():
    for _ in range(15):
        stdout, returncode = run("mc alias set local http://minio:9000 minioadmin minioadmin")
        if returncode == 0:
            return True
        time.sleep(2)
    return False


def reset():
    env = {
        **os.environ,
        "MC_HOST_local": "http://minioadmin:minioadmin@minio:9000",
        "MC_HOST_cold": "http://minioadmin:minioadmin@minio-cold:9000",
    }
    options = {"env": env, "check": True, "timeout": 30}
    try:
        # A missing cold server must be detected before wiping the primary disks.
        subprocess.run(["mc", "ready", "cold"], **options)
        subprocess.run(["mc", "mb", "--ignore-existing", "cold/docvault-cold"], **options)

        print("Остановка minio...")
        subprocess.run(["docker", "stop", "s3-minio"], **options)
        try:
            print("Очистка дисков...")
            drives = [f"/app/drive{i}" for i in range(1, 5)]
            subprocess.run(["find", *drives, "-mindepth", "1", "-delete"], **options)
        finally:
            print("Запуск minio...")
            subprocess.run(["docker", "start", "s3-minio"], **options)

        subprocess.run(["mc", "ready", "local"], **options)
        subprocess.run(["mc", "mb", "--ignore-existing", "local/docvault"], **options)
        subprocess.run([
            "mc", "ilm", "tier", "add", "minio", "local", "COLD",
            "--endpoint", "http://minio-cold:9000", "--access-key", "minioadmin",
            "--secret-key", "minioadmin", "--bucket", "docvault-cold",
            "--prefix", f"docvault/{uuid4().hex}/",
        ], **options)

        print("Настройка вебхуков и событий...")
        subprocess.run([
            "mc", "admin", "config", "set", "local", "notify_webhook:primary",
            "endpoint=http://worker:8090", "queue_limit=10000",
        ], **options)
        subprocess.run(["mc", "admin", "service", "restart", "--json", "local"], **options)
        subprocess.run(["mc", "ready", "local"], **options)
        subprocess.run([
            "mc", "event", "add", "local/docvault", "arn:minio:sqs::primary:webhook",
            "--event", "put", "--prefix", "docs/", "--suffix", ".pdf",
        ], **options)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        command = " ".join(error.cmd[:3])
        detail = (f"код {error.returncode}" if isinstance(error, subprocess.CalledProcessError)
                  else f"нет ответа за {error.timeout} с")
        sys.exit(f"[FAIL] reset: {command}: {detail}")

    print("Готово. Настройте S3 и выполните `helper check <сценарий>`.")
    print("События настроены: загрузите PDF в docs/{api_key}/originals/ и дождитесь конвертации.")


def check(scenarios):
    if scenarios == ["all"]:
        scenarios = []
    sys.exit(subprocess.run(["python3", "check.py"] + scenarios).returncode)


def erasure():
    print("=== EC test ===")
    key = "docs/erasure-test/originals/test.pdf"
    with open("/tmp/e.pdf", "wb") as f:
        f.write(b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R>>endobj\n"
                b"4 0 obj<</Length 4>>stream\nBT ET\nendstream\nendobj\n"
                b"xref\n0 5\ntrailer<</Size 5/Root 1 0 R>>\nstartxref\n0\n%%EOF\n")
    run(f"mc cp /tmp/e.pdf local/docvault/{key}")

    before, _ = run(f"mc cat local/docvault/{key} | md5sum")
    print("md5 до:", before.strip())

    print("Остановка MinIO, удаление drive3...")
    sh("docker stop s3-minio")
    sh("find /app/drive3 -mindepth 1 -delete")
    sh("docker start s3-minio")
    wait_minio()
    run("mc alias set local http://minio:9000 minioadmin minioadmin")

    after, _ = run(f"mc cat local/docvault/{key} | md5sum")
    print("md5 после :", after.strip())
    print("MATCH" if before.strip() == after.strip() else "MISMATCH")
    print(run("mc admin heal -r local/docvault")[0])


def logs():
    name = sys.argv[2] if len(sys.argv) > 2 else "worker"
    container = {"worker": "s3-worker", "minio": "s3-minio"}.get(name, name)
    subprocess.run(["docker", "logs", container, "--tail", "100", "-f"])


COMMANDS = {
    "reset": reset,
    "erasure": erasure,
    "logs": logs,
    "help": lambda: print(__doc__),
}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    name = sys.argv[1]
    if name == "check":
        check(sys.argv[2:])
    elif name in COMMANDS:
        COMMANDS[name]()
    else:
        print(__doc__); sys.exit(1)
