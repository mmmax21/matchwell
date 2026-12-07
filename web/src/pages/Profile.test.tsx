import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { db } from "../mocks/db";
import { server } from "../mocks/server";
import { renderApp } from "../test/render";

const png = (bytes = 10, name = "a.png", type = "image/png") => new File([new Uint8Array(bytes)], name, { type });

/** 数一下发到 /api/photos 的 POST。 */
function countUploads() {
  const n = { value: 0 };
  server.events.on("request:start", ({ request }) => {
    if (request.method === "POST" && new URL(request.url).pathname === "/api/photos") n.value += 1;
  });
  return n;
}

describe("我的档案", () => {
  it("显示三种可见性的标签、不愿透露、待确认", async () => {
    renderApp("/profile", "in_pool_waiting");
    const about = await screen.findByRole("region", { name: "关于我" });
    const row = (label: string) => within(about).getByText(label).closest("li")!;
    expect(within(row("称呼")).getByText("对方能看到")).toBeInTheDocument();
    expect(within(row("资产")).getByText("只用来匹配")).toBeInTheDocument();
    expect(within(row("年收入")).getByText("先问我")).toBeInTheDocument();
    expect(within(row("体重")).getByText("不愿透露")).toBeInTheDocument();
    expect(within(row("体重")).queryByText("对方能看到")).toBeNull();
    expect(within(row("养宠物")).getByText("待确认")).toBeInTheDocument();
    expect(within(row("称呼")).queryByText("待确认")).toBeNull();
    const looking = screen.getByRole("region", { name: "我在找" });
    expect(within(within(looking).getByText("他介意我经常出差吗").closest("li")!).getByText("待确认")).toBeInTheDocument();
  });

  it("我想找什么样的人下面有只用来匹配的说明", async () => {
    renderApp("/profile", "in_pool_waiting");
    const ideal = await screen.findByRole("region", { name: "我想找什么样的人" });
    expect(within(ideal).getByText("这段话只用来匹配，不会给对方看。")).toBeInTheDocument();
  });

  it("空档案显示去聊天的引导", async () => {
    const { user, router } = renderApp("/profile", "new_user");
    expect(await screen.findByText("我们还没聊过，先去聊聊吧")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "关于我" })).toBeNull();
    await user.click(screen.getByRole("link", { name: "去聊天" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/chat"));
  });

  it("底部按钮去聊天页", async () => {
    const { user, router } = renderApp("/profile", "in_pool_waiting");
    await user.click(await screen.findByRole("link", { name: "想改什么，直接告诉我" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/chat"));
  });

  it("上传成功后照片出现；第 4 张时没有添加入口", async () => {
    const { user } = renderApp("/profile", "new_user");
    const input = await screen.findByLabelText("添加照片");
    await user.upload(input, png());
    expect(await screen.findByAltText("我的照片 1")).toBeInTheDocument();
    await user.upload(screen.getByLabelText("添加照片"), png());
    await screen.findByAltText("我的照片 2");
    await user.upload(screen.getByLabelText("添加照片"), png());
    await screen.findByAltText("我的照片 3");
    await waitFor(() => expect(screen.queryByLabelText("添加照片")).toBeNull());
    expect(db.users.get("u_1")!.photos).toHaveLength(3);
  });

  it("选了 PDF 或 9 MB 的图片时提示且不发请求", async () => {
    const uploads = countUploads();
    renderApp("/profile", "new_user");
    const input = await screen.findByLabelText("添加照片");
    // 有的手机相册会绕过 accept，所以直接触发 change 事件
    fireEvent.change(input, { target: { files: [png(4, "a.pdf", "application/pdf")] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("只能传 JPEG 或 PNG");
    fireEvent.change(screen.getByLabelText("添加照片"), { target: { files: [png(9 * 1024 * 1024, "big.jpg", "image/jpeg")] } });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("超过 8 MB"));
    expect(uploads.value).toBe(0);
    server.events.removeAllListeners();
  });

  it("删除前要确认，确认后照片消失", async () => {
    const { user } = renderApp("/profile", "in_pool_waiting");
    await user.click(await screen.findByRole("button", { name: "删除第 1 张照片" }));
    const dialog = screen.getByRole("dialog", { name: "删掉这张照片？" });
    await user.click(within(dialog).getByRole("button", { name: "先不删" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByAltText("我的照片 1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "删除第 1 张照片" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "删掉" }));
    await waitFor(() => expect(screen.queryByAltText("我的照片 1")).toBeNull());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(db.users.get("u_1")!.photos).toHaveLength(0);
  });

  it("上传失败显示后端的说明", async () => {
    server.use(http.post("/api/photos", () =>
      HttpResponse.json({ error: { code: "invalid", message: "这张图片看不清，换一张吧" } }, { status: 422 })));
    const { user } = renderApp("/profile", "new_user");
    await user.upload(await screen.findByLabelText("添加照片"), png());
    expect(await screen.findByRole("alert")).toHaveTextContent("这张图片看不清，换一张吧");
    expect(screen.queryByAltText("我的照片 1")).toBeNull();
  });
});
