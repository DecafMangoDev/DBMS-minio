# Домашнее задание №5. Объектные хранилища

## 0. Стенд

![img.png](screenshots/0/build-images.png)
![img.png](screenshots/0/container-startup.png)
![img.png](screenshots/0/reset.png)
![img.png](screenshots/0/check.png)

## 1. REST API

Сервис DocVault реализован на Python. Команды для запуска:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

![img.png](screenshots/1/start-app-1.png)
![img.png](screenshots/1/start-app-2.png)
![img.png](screenshots/1/check.png)

## 2. Структура и метаданные

![img.png](screenshots/2/load-files.png)
![img.png](screenshots/2/check.png)

## 3. Версионирование

![img.png](screenshots/3/versioning-1.png)
![img.png](screenshots/3/versioning-2.png)
![img.png](screenshots/3/check.png)

# 4. Multipart

![img.png](screenshots/4/load-big-file.png)
![img.png](screenshots/4/check.png)

# 5. Presigned URL + policy

Была написана политика доступа:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowPublicObjectReads",
      "Effect": "Allow",
      "Principal": {"AWS": ["*"]},
      "Action": ["s3:GetObject"],
      "Resource": ["arn:aws:s3:::docvault/public/*"]
    }
  ]
}
```

![img.png](screenshots/5/prepare.png)
![img.png](screenshots/5/check.png)

## 6. Lifecycle

Была написана политика жизненного цикла:

```json
{
  "Rules": [
    {
      "ID": "ExpireOldVersions",
      "Status": "Enabled",
      "Filter": {"Prefix": "docs/"},
      "NoncurrentVersionExpiration": {"NoncurrentDays": 7}
    },
    {
      "ID": "TransitionConverted",
      "Status": "Enabled",
      "Filter": {
        "And": {
          "Prefix": "docs/",
          "Tags": [{"Key": "type", "Value": "converted"}]
        }
      },
      "Transition": {"Days": 1, "StorageClass": "COLD"}
    }
  ]
}
```

В функции reset скрипта helper.py была ошибка.
Некорректно была прописана команда для подключения инстанса COLD: не был указан алиас local.
Также по правилам использования команды mc ilm tier надо использовать отдельный инстанс minio, иначе отлавливался deadlock.
По этой причине был поднят дополнительный инстанс minio-cold и поправлен скрипт helper.py

![img.png](screenshots/6/load-rule.png)
![img.png](screenshots/6/check.png)

## 7. События + конвертация

Ранее мы уже загружали файлы contract.pdf и big.pdf.

![img.png](screenshots/7/show-docs.png)
![img.png](screenshots/7/check.png)

## 8. Отказоустойчивость

![img.png](screenshots/8/check.png)

## 9. Analytics + S3 Select

![img.png](screenshots/9/prepare.png)

Анализ исходного кода текущей версии образа и документации выяснилось, что не поддерживаются запросы с GROUP BY.
Поэтому для компромисса был поправлен check.py: группировка была заменена на последовательный подсчет.

![img.png](screenshots/9/check.png)

## 10. Финальная проверка

```
decafmango@decafmangos-MacBook-Pro db5 % docker compose run --rm helper check all
[+] Creating 2/2
 ✔ Container db5-minio-cold-1  Running                                                                                                                                          0.0s
 ✔ Container s3-minio          Running                                                                                                                                          0.0s
=== Проверка (S3=http://minio:9000, API=http://host.docker.internal:8000) ===
[OK]   MinIO доступен

=== 1. Инфраструктура ===
[OK]   бакет docvault доступен
[OK]   4 диска примонтированы (drive1..drive4)
[OK]   mc admin info: диски online

=== 2. Структура и метаданные ===
[FAIL] docs/user-12345/originals/contract.pdf не найден

=== 3. Версионирование ===
[OK]   версионирование включено
[OK]   5 версий (≥3)
[OK]   delete marker есть
[OK]   restore by versionId: объект снова доступен

=== 4. Multipart ===
[OK]   multipart docs/user-12345/originals/big.pdf: 10 частей

=== 5. Presigned + policy ===
[OK]   presigned TTL=3600
[OK]   public/example.txt анонимно → 200
[OK]   originals закрыт (403)

=== 6. Lifecycle ===
[OK]   ExpireOldVersions: docs/, NoncurrentDays=7
[OK]   TransitionConverted: Days=1, StorageClass=COLD
[OK]   TransitionConverted: filter type=converted
[OK]   уровень хранения COLD зарегистрирован

=== 7. События + конвертация (E2E) ===
[OK]   event rule настроен
  загрузка docs/check-99072c81/originals/test.pdf, ждем worker (до 30 с.)...
[OK]   worker сконвертировал docs/check-99072c81/converted/text/test.txt

=== 8. Erasure Coding ===
[SKIP] выполните `helper erasure`

=== 9. S3 Select ===
[OK]   POST /api/v1/analytics/rebuild → 200
  ключ analytics/2026-12-01/audit_report.csv
[OK]   Число файлов по владельцам: {'': 2, 'user-12345': 6}
[OK]   Сумма байтов по типам: {'': 219, 'converted': 21884, 'original': 52805797}

=== 10. REST API ===
[OK]   GET /documents → 200
[OK]   POST /documents → 200, doc_id=61fee528-4917-499d-b544-06ef272835a1
[OK]   файл появился в S3 (1 шт.)
[OK]   POST не-PDF → 415 + UNSUPPORTED_FORMAT
[OK]   GET /url owner → 200, TTL=3600
[OK]   GET /url attacker → 404 (доступа нет)
[OK]   POST /analytics/rebuild → 200

=== PASS=28 FAIL=1 SKIP=1 ===
```

Проверка структуры вернула `FAIL`, потому что актуальным для `contract.pdf`
был маркер удаления. Следующая проверка удалила маркер и восстановила доступ к PDF.
