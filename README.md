# Study-AI-assistant-Helper

## PDF scanning

Uploading a PDF through `POST /pdf-uploads` stores the file and queues a
Celery document-scan task. The optional multipart `unit` field is a positive
integer and defaults to `1`; the uploaded title and unit are saved in
`ocr_title`, with one `ocr_data` row per extracted page.

Previously uploaded files can be queued with
`POST /document-scans/{upload_id}?unit=1`. The endpoint returns HTTP 202 with
the Celery task ID. Start a worker from the project environment with:

```sh
celery -A study_ai_assistant_helper.celery:celery worker --loglevel=info
```

The API and worker must use the same database, Redis broker, and uploaded-file
storage. Image-only PDF OCR also requires Tesseract and Poppler to be installed.