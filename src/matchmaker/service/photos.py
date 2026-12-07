"""照片存取和签名链接（PRD 14.3）。照片放在不公开的目录里，只能通过带签名、1 小时有效的链接访问。"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from matchmaker.service import repo
from matchmaker.service.tables import Photo

MAX_PHOTOS = 3
MAX_BYTES = 8 * 1024 * 1024
LINK_TTL = timedelta(hours=1)
_MAGIC = {"image/jpeg": (b"\xff\xd8\xff",), "image/png": (b"\x89PNG\r\n\x1a\n",)}
_EXT = {"image/jpeg": "jpg", "image/png": "png"}


class PhotoError(ValueError):
    """照片不合法（类型、大小、张数）。message 是给用户看的中文。"""


class PhotoStore:
    def __init__(self, root: Path, signing_key: bytes):
        self.root = Path(root)
        self.key = signing_key

    # ---------------------------------------------------------------- 存取

    def save(self, session: Session, user_id: str, data: bytes, content_type: str, now: datetime) -> Photo:
        content_type = (content_type or "").split(";")[0].strip().lower()
        if content_type == "image/jpg":
            content_type = "image/jpeg"
        if content_type not in _MAGIC:
            raise PhotoError("只支持 JPEG 和 PNG 照片")
        if not data.startswith(_MAGIC[content_type]):
            raise PhotoError("文件内容不是有效的 JPEG 或 PNG 图片")
        if len(data) > MAX_BYTES:
            raise PhotoError("照片不能超过 8 MB")
        existing = repo.photos_of(session, user_id)
        if len(existing) >= MAX_PHOTOS:
            raise PhotoError(f"最多上传 {MAX_PHOTOS} 张照片")
        photo_id = repo.new_id("p")
        path = self.root / user_id / f"{photo_id}.{_EXT[content_type]}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        position = max((p.position for p in existing), default=-1) + 1
        row = Photo(id=photo_id, user_id=user_id, path=str(path.relative_to(self.root)), content_type=content_type,
                    position=position, created_at=now)
        session.add(row)
        session.flush()
        return row

    def delete(self, session: Session, user_id: str, photo_id: str) -> bool:
        row = session.get(Photo, photo_id)
        if row is None or row.user_id != user_id:
            return False
        (self.root / row.path).unlink(missing_ok=True)
        session.delete(row)
        session.flush()
        return True

    def delete_all(self, session: Session, user_id: str) -> None:
        for row in repo.photos_of(session, user_id):
            (self.root / row.path).unlink(missing_ok=True)
            session.delete(row)
        session.flush()

    def read(self, row: Photo) -> bytes:
        return (self.root / row.path).read_bytes()

    # ---------------------------------------------------------------- 签名链接

    def _sig(self, photo_id: str, exp: int) -> str:
        return hmac.new(self.key, f"{photo_id}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()

    def signed_url(self, photo_id: str, now: datetime) -> str:
        exp = int((now + LINK_TTL).timestamp())
        return f"/api/photo/{photo_id}?exp={exp}&sig={self._sig(photo_id, exp)}"

    def verify(self, photo_id: str, exp: int | str, sig: str, now: datetime) -> bool:
        try:
            exp_i = int(exp)
        except (TypeError, ValueError):
            return False
        if exp_i < int(now.timestamp()) or exp_i > int((now + LINK_TTL).timestamp()) + 1:
            return False
        return hmac.compare_digest(self._sig(photo_id, exp_i), str(sig or ""))
