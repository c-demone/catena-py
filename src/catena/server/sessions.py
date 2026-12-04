# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""code-server sessions on the cluster (see catena.sessions)."""
from fastapi import APIRouter, HTTPException

from .. import sessions as s
from .schemas import SessionIn

router = APIRouter(tags=['sessions'])


@router.get('')
def list_sessions():
    return s.list_sessions()


@router.post('', status_code=201)
def start(body: SessionIn):
    try:
        return s.start_session(**body.model_dump())
    except (ValueError, RuntimeError) as e:
        raise HTTPException(422, str(e))


@router.get('/{sid}')
def get(sid: str):
    found = s.get_session(sid)
    if found is None:
        raise HTTPException(404, f"no session {sid}")
    return found


@router.post('/{sid}/connect')
def connect(sid: str):
    try:
        return {'url': s.connect(sid), 'password': s.password_for(sid)}
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@router.delete('/{sid}')
def stop(sid: str):
    try:
        return s.stop_session(sid)
    except LookupError as e:
        raise HTTPException(404, str(e))

