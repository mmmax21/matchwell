import type { ReactNode } from "react";
import { Link } from "react-router";

/** 页面顶部的标题。给了 back 时左边有返回链接。 */
export function PageHeader({ title, back, right }: { title: ReactNode; back?: string; right?: ReactNode }) {
  return (
    <header className="page-head">
      {back ? (
        <Link to={back} className="page-back" aria-label="返回">
          ‹
        </Link>
      ) : (
        <span className="page-back-spacer" />
      )}
      <h1 className="page-title">{title}</h1>
      <span className="page-head-right">{right}</span>
    </header>
  );
}
