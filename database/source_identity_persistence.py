#!/usr/bin/env python3
"""Idempotent SourceIdentity persistence for Google Drive-backed school sources."""
from __future__ import annotations

import uuid
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from database.runtime_worker_preflight import normalize_dsn
from database.source_registration import (
    SourceRegistrationError, check_source_registration, lock_source_registration,
    require_drive_file_id,
)


def _stable_uuid(kind: str, *parts: object) -> uuid.UUID:
    seed = "|".join(str(x) for x in parts)
    return uuid.uuid5(uuid.NAMESPACE_URL, f"bridge-school:{kind}:{seed}")


def drive_source_id(source_drive_id: str) -> uuid.UUID:
    return _stable_uuid("source", "google-drive", source_drive_id)


def drive_source_native_key(source_drive_id: str) -> str:
    return f"google-drive:{source_drive_id}"


def ensure_drive_source_identity(
    raw_dsn: str,
    *,
    source_drive_id: str,
    display_name: str | None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Bind one existing source row to its stable provider-native Drive key."""
    dsn = normalize_dsn(raw_dsn)
    if not dsn:
        raise ValueError("BRIDGE_WORKER_DATABASE_URL is not configured")
    with psycopg.connect(dsn, connect_timeout=10, application_name="bridge-source-identity-persistence") as conn:
        return ensure_drive_source_identity_on_connection(conn, source_drive_id=source_drive_id,
                                                         display_name=display_name, job_id=job_id)


def ensure_drive_source_identity_on_connection(conn, *, source_drive_id, display_name, job_id=None):
    """Existing writer on an authorized connection; use an outer transaction
    to combine helpers atomically (an idle connection commits this transaction).
    Acquire the shared source barrier before any outer application write/row or
    advisory lock; the actual transaction must be READ COMMITTED.
    """
    source_drive_id = require_drive_file_id(source_drive_id)

    source_id = drive_source_id(source_drive_id)
    native_key = drive_source_native_key(source_drive_id)
    identity_id = _stable_uuid("source-identity", source_id, native_key)
    attributes = {
        "provider": "google_drive",
        "drive_file_id": source_drive_id,
        "locator": f"gdrive:file:{source_drive_id}",
        "identity_kind": "provider_native_file",
        "job_id": job_id,
    }

    with conn.transaction():
        with conn.cursor() as cur:
            lock_source_registration(cur)
            cur.execute("""SELECT s.school_id, sc.stable_name, sc.status
                           FROM public.source s JOIN public.school sc USING (school_id)
                           WHERE s.source_id=%s""",
                        (source_id,))
            source_row = cur.fetchone()
            if source_row is None:
                raise RuntimeError("SOURCE_IDENTITY_SOURCE_NOT_FOUND")
            if source_row[1:] != ("Школа спортивного бриджа", "active"):
                raise SourceRegistrationError("SOURCE_REGISTRATION_CONFLICT")
            check_source_registration(cur, school_id=source_row[0], source_id=source_id,
                                      locator=f"gdrive:file:{source_drive_id}")
            cur.execute(
                """
                INSERT INTO public.source_identity
                    (source_identity_id, source_id, source_native_key,
                     display_name, attributes, first_seen_at, last_seen_at)
                VALUES (%s, %s, %s, %s, %s, now(), now())
                ON CONFLICT (source_id, source_native_key) DO UPDATE
                   SET display_name=COALESCE(EXCLUDED.display_name, public.source_identity.display_name),
                       attributes=public.source_identity.attributes || EXCLUDED.attributes,
                       last_seen_at=now()
                 WHERE public.source_identity.display_name IS DISTINCT FROM
                           COALESCE(EXCLUDED.display_name, public.source_identity.display_name)
                    OR public.source_identity.attributes IS DISTINCT FROM
                           (public.source_identity.attributes || EXCLUDED.attributes)
                    OR EXCLUDED.attributes->>'job_id' IS NULL
                RETURNING source_identity_id, first_seen_at, last_seen_at
                """,
                (
                    identity_id,
                    source_id,
                    native_key,
                    display_name,
                    Jsonb(attributes),
                ),
            )
            stored = cur.fetchone()
            if stored is None:
                # An exact replay held the conflict lock without touching last_seen_at.
                cur.execute(
                    """SELECT source_identity_id, first_seen_at, last_seen_at
                         FROM public.source_identity
                        WHERE source_id=%s AND source_native_key=%s""",
                    (source_id, native_key),
                )
                stored = cur.fetchone()
                if stored is None:
                    raise SourceRegistrationError("SOURCE_REGISTRATION_CONFLICT")
            stored_id, first_seen_at, last_seen_at = stored
            check_source_registration(cur, school_id=source_row[0], source_id=source_id,
                                      locator=f"gdrive:file:{source_drive_id}")

    return {
        "source_identity_id": str(stored_id),
        "source_id": str(source_id),
        "source_native_key": native_key,
        "first_seen_at": first_seen_at.isoformat(),
        "last_seen_at": last_seen_at.isoformat(),
    }
