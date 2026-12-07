// 自己的照片：最多 3 张，可以加、可以删（删之前问一句）。
// 选图后先在浏览器里检查类型和大小，不合格直接提示，不发请求。

import { useState, type ChangeEvent } from "react";
import { ApiError } from "../api/client";
import { MAX_PHOTO_BYTES, MAX_PHOTOS, PHOTO_TYPES, useDeletePhoto, usePhotos, useUploadPhoto } from "../api/hooks";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { PhotoStrip } from "./PhotoStrip";

export function checkPhoto(file: File): string | null {
  if (!PHOTO_TYPES.includes(file.type)) return "只能传 JPEG 或 PNG 格式的照片";
  if (file.size > MAX_PHOTO_BYTES) return "这张照片超过 8 MB 了，换一张小一点的吧";
  return null;
}

const messageOf = (e: unknown) => (e instanceof ApiError ? e.message : "没传上去，稍后再试一下");

export function PhotoUploader() {
  const photos = usePhotos();
  const upload = useUploadPhoto();
  const remove = useDeletePhoto();
  const [problem, setProblem] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const list = photos.data ?? [];
  const canAdd = !photos.isPending && list.length + (upload.isPending ? 1 : 0) < MAX_PHOTOS;

  function onPick(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";             // 同一张图删掉后还能再选
    if (!file) return;
    const bad = checkPhoto(file);
    setProblem(bad);
    if (bad) return;
    upload.mutate(file, { onError: (err) => setProblem(messageOf(err)) });
  }

  function onDelete(id: string) {
    remove.mutate(id, {
      onSuccess: () => setConfirming(null),
      onError: (err) => {
        setConfirming(null);
        setProblem(messageOf(err));
      },
    });
  }

  return (
    <section className="card" aria-labelledby="photos-title">
      <h2 id="photos-title" className="card-title">我的照片</h2>
      <p className="card-hint">最多 {MAX_PHOTOS} 张。配对时对方能看到。</p>
      {photos.isError && <Notice kind="error">{messageOf(photos.error)}</Notice>}
      <PhotoStrip
        photos={list.map((p, i) => ({
          key: p.id,
          url: p.url,
          alt: `我的照片 ${i + 1}`,
          extra: (
            <button type="button" className="photo-del" aria-label={`删除第 ${i + 1} 张照片`} onClick={() => setConfirming(p.id)}>
              ×
            </button>
          ),
        }))}
      >
        {upload.isPending && (
          <li className="photo-tile photo-placeholder" role="status" aria-label="正在上传">
            <span className="photo-spinner" />
            上传中…
          </li>
        )}
        {canAdd && (
          <li className="photo-tile">
            <label className="photo-add">
              <input type="file" accept={PHOTO_TYPES.join(",")} className="visually-hidden" onChange={onPick} aria-label="添加照片" />
              <span aria-hidden="true">＋</span>
              <span>添加照片</span>
            </label>
          </li>
        )}
      </PhotoStrip>
      {problem && <Notice kind="error">{problem}</Notice>}

      {confirming && (
        <div className="sheet-backdrop">
          <div className="sheet" role="dialog" aria-modal="true" aria-labelledby="del-title">
            <p id="del-title" className="sheet-title">删掉这张照片？</p>
            <Button variant="danger" block loading={remove.isPending} loadingText="正在删除…" onClick={() => onDelete(confirming)}>
              删掉
            </Button>
            <Button variant="secondary" block disabled={remove.isPending} onClick={() => setConfirming(null)}>
              先不删
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}
