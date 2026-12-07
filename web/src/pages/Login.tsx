import { type FormEvent, useEffect, useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router";
import { ApiError, auth } from "../api/client";
import { useLogin, useRequestCode } from "../api/hooks";
import { Button } from "../components/Button";
import { Notice } from "../components/Notice";

const PHONE = /^1\d{10}$/;
const RESEND_SECONDS = 60;

/** 只回到站内的地址，防止被带去别的网站。 */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/login") ? next : "/";
}

export function LoginPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const next = safeNext(params.get("next"));
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const [wait, setWait] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const requestCode = useRequestCode();
  const login = useLogin();

  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  if (auth.get()) return <Navigate to={next} replace />;

  const phoneOk = PHONE.test(phone);
  const codeOk = /^\d{6}$/.test(code);

  const sendCode = () => {
    if (!phoneOk || wait > 0 || requestCode.isPending) return;
    setError(null);
    requestCode.mutate(
      { phone },
      {
        onSuccess: () => {
          setCodeSent(true);
          setWait(RESEND_SECONDS);
        },
        onError: (e) => {
          setError(e instanceof ApiError ? e.message : "没能发出验证码，稍后再试一下");
          if (e instanceof ApiError && e.code === "too_many") setCodeSent(true);
        },
      },
    );
  };

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    if (!phoneOk || !codeOk || login.isPending) return;
    setError(null);
    login.mutate(
      { phone, code },
      {
        onSuccess: () => navigate(next, { replace: true }),
        onError: (e) => setError(e instanceof ApiError && e.code === "invalid" ? "验证码不对，再看一眼" :
          e instanceof ApiError ? e.message : "登录没成功，稍后再试一下"),
      },
    );
  };

  return (
    <div className="login">
      <div className="login-brand">
        <div className="login-logo" aria-hidden="true">♡</div>
        <h1 className="login-title">认识合适的人</h1>
        <p className="login-sub">先聊聊你自己，剩下的交给我</p>
      </div>
      <form className="login-form" onSubmit={submit} noValidate>
        <label className="field">
          <span className="field-label">手机号</span>
          <input
            className="input"
            inputMode="numeric"
            autoComplete="tel"
            maxLength={11}
            placeholder="11 位手机号"
            value={phone}
            onChange={(e) => setPhone(e.target.value.replace(/\D/g, "").slice(0, 11))}
          />
        </label>
        <Button variant="secondary" block onClick={sendCode} disabled={!phoneOk || wait > 0} loading={requestCode.isPending}
          loadingText="正在发送…">
          {wait > 0 ? `${wait} 秒后可以重新获取` : codeSent ? "重新获取验证码" : "获取验证码"}
        </Button>
        {codeSent && (
          <label className="field">
            <span className="field-label">验证码</span>
            <input
              className="input"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              placeholder="6 位验证码"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
            />
          </label>
        )}
        {error && <Notice kind="error">{error}</Notice>}
        {codeSent && (
          <Button type="submit" block disabled={!phoneOk || !codeOk} loading={login.isPending} loadingText="正在登录…">
            登录
          </Button>
        )}
      </form>
      <p className="login-privacy">
        登录后，我会通过聊天了解你的基本情况、你想找什么样的人，还会请你传几张照片。配对时，对方能看到你的照片、称呼和你同意给对方看的信息；
        你的择偶要求，以及你标成“只用来匹配”的内容，都不会给对方看。你可以随时查看自己的档案，也可以随时删除账号和全部资料。
      </p>
    </div>
  );
}
