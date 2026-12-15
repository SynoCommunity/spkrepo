# -*- coding: utf-8 -*-
"""S3-compatible CDN log source adapter."""

import gzip

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from ..application.ingest import LogSourceError


class S3LogSource:
    """List, stream and delete objects from the CDN log bucket."""

    def __init__(self, client, bucket, prefix):
        self._client = client
        self._bucket = bucket
        self._prefix = prefix

    @classmethod
    def from_config(cls, config):
        client = boto3.client(
            "s3",
            endpoint_url=config["OBJECT_STORAGE_LOGS_ENDPOINT"],
            aws_access_key_id=config["OBJECT_STORAGE_LOGS_ACCESS_KEY"],
            aws_secret_access_key=config["OBJECT_STORAGE_LOGS_SECRET_KEY"],
            region_name=config["OBJECT_STORAGE_LOGS_REGION"],
        )
        return cls(
            client,
            config["OBJECT_STORAGE_LOGS_BUCKET"],
            config.get("OBJECT_STORAGE_LOGS_PREFIX", "logs/"),
        )

    def list_keys(self):
        try:
            response = self._client.list_objects_v2(
                Bucket=self._bucket, Prefix=self._prefix
            )
        except (BotoCoreError, ClientError) as e:
            raise LogSourceError(str(e)) from e
        return [obj["Key"] for obj in response.get("Contents", [])]

    def iter_lines(self, key):
        try:
            body = self._client.get_object(Bucket=self._bucket, Key=key)["Body"]
            lines = gzip.open(body, "rt") if key.endswith(".gz") else body.iter_lines()
            yield from lines
        except (BotoCoreError, ClientError) as e:
            raise LogSourceError(str(e)) from e

    def delete(self, key):
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except (BotoCoreError, ClientError) as e:
            raise LogSourceError(str(e)) from e
