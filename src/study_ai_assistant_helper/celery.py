import os

from celery import Celery
from study_ai_assistant_helper.app.config.settings import redis_settings

celery = Celery(
    __name__,
    broker=redis_settings.CELERY_BROKER_URL,
    backend=redis_settings.CELERY_RESULT_BACKEND,
)
celery.autodiscover_tasks(
    [
        "study_ai_assistant_helper.app.features.pdf_upload",
        "study_ai_assistant_helper.app.features.document_scanner",
    ]
)

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)