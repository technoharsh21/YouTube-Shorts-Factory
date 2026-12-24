"""FastAPI dependencies for user authentication and project-scoped access control."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status

from ..auth.service import AuthService
from ..db.database import Database
from ..db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from ..models import Artifact, Project, SourceVideo, User

_db_ref: Database | None = None


def init_auth_deps(db: Database) -> None:
    """Bind the Database instance used by auth dependencies."""
    global _db_ref
    _db_ref = db


def _get_db() -> Database:
    if _db_ref is None:
        raise RuntimeError("auth dependencies have not been initialized")
    return _db_ref


def extract_token(request: Request) -> str | None:
    """Extract bearer token from Authorization header or `token` query param."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    q_token = request.query_params.get("token", "").strip()
    return q_token or None


def get_optional_user(request: Request) -> User | None:
    """Return the authenticated user if a valid token is present, else None."""
    token = extract_token(request)
    if not token:
        return None
    return AuthService(_get_db()).get_user_by_token(token)


def get_current_user(request: Request) -> User:
    """Require an authenticated user; raise 401 otherwise."""
    user = get_optional_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_project_access(db: Database, project_id: str, user: User) -> Project:
    """Verify the project exists and belongs to `user` (404 otherwise)."""
    proj = ProjectRepository(db).get(project_id)
    if proj is None or proj.user_id != user.id:
        raise HTTPException(status_code=404, detail="project not found")
    return proj


def require_source_access(
    db: Database, source_id: str, user: User
) -> SourceVideo:
    """Verify the source video exists and belongs to a project owned by `user`."""
    src = SourceVideoRepository(db).get(source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="source video not found")
    require_project_access(db, src.project_id, user)
    return src


def require_short_access(db: Database, short_id: str, user: User) -> Any:
    """Verify the short exists and belongs to a project owned by `user`."""
    short = ShortRepository(db).get(short_id)
    if short is None:
        raise HTTPException(status_code=404, detail="short not found")
    require_project_access(db, short["project_id"], user)
    return short


def require_run_access(db: Database, run_id: str, user: User) -> Any:
    """Verify the candidate run exists and belongs to a project owned by `user`."""
    run = CandidateRunRepository(db).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="candidate run not found")
    require_project_access(db, run["project_id"], user)
    return run


def require_candidate_access(
    db: Database, candidate_id: str, user: User
) -> Any:
    """Verify the candidate exists and belongs to a project owned by `user`."""
    cand = CandidateRepository(db).get(candidate_id)
    if cand is None:
        raise HTTPException(status_code=404, detail="candidate not found")
    require_project_access(db, cand.project_id, user)
    return cand


def require_artifact_access(
    db: Database, artifact_id: str, user: User
) -> Artifact:
    """Verify the artifact exists and belongs to a project owned by `user`."""
    art = ArtifactRepository(db).get(artifact_id)
    if art is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    if art.project_id is not None:
        require_project_access(db, art.project_id, user)
    return art


def require_compilation_access(
    db: Database, compilation_id: str, user: User
) -> Project:
    """Verify the core compilation exists and its project belongs to `user`."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT project_id FROM core_compilations WHERE id = ?",
            (compilation_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="compilation not found")
    return require_project_access(db, str(row["project_id"]), user)


def require_batch_access(
    db: Database, batch_id: str, user: User
) -> Project:
    """Verify the core batch exists and its project belongs to `user`."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT project_id FROM core_batches WHERE id = ?",
            (batch_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="batch not found")
    return require_project_access(db, str(row["project_id"]), user)
