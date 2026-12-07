import type { ReactNode } from "react";

export type StripPhoto = { key: string; url: string; alt: string; extra?: ReactNode };

/** 一排照片，宽度不够时横向滑动。extra 放在每张照片的角上（比如删除按钮）。 */
export function PhotoStrip({ photos, children }: { photos: StripPhoto[]; children?: ReactNode }) {
  return (
    <ul className="photo-strip">
      {photos.map((p) => (
        <li key={p.key} className="photo-tile">
          <img src={p.url} alt={p.alt} loading="lazy" />
          {p.extra}
        </li>
      ))}
      {children}
    </ul>
  );
}
