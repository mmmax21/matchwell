import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { addDays, shanghaiDate } from "../lib/time";
import { db } from "../mocks/db";
import { renderApp } from "../test/render";

const PAGE = "/matches/m_7/feedback";
const radio = (name: string) => screen.getByRole("radio", { name });
const lastBody = () => db.matches.get("m_7")!.lastBody;

describe("见面反馈", () => {
  it("选没见成时只提交 met", async () => {
    const { user } = renderApp(PAGE, "feedback");
    const submit = await screen.findByRole("button", { name: "提交" });
    expect(submit).toBeDisabled();
    expect(screen.queryByRole("radiogroup", { name: "愿意再见吗？" })).toBeNull();
    await user.click(radio("没见成"));
    expect(radio("没见成")).toHaveAttribute("aria-checked", "true");
    await user.click(submit);
    expect(await screen.findByText("谢谢你告诉我！")).toBeInTheDocument();
    expect(lastBody()).toEqual({ met: "no" });
  });

  it("选改期必须选今天之后的日期", async () => {
    const { user } = renderApp(PAGE, "feedback");
    await user.click(await screen.findByRole("radio", { name: "改期了" }));
    const date = screen.getByLabelText("改到哪天");
    const tomorrow = addDays(shanghaiDate(new Date()), 1);
    expect(date).toHaveAttribute("min", tomorrow);
    const submit = screen.getByRole("button", { name: "提交" });
    expect(submit).toBeDisabled();
    await user.type(date, shanghaiDate(new Date()));                // 今天不行
    expect(submit).toBeDisabled();
    await user.clear(date);
    await user.type(date, addDays(tomorrow, 2));
    expect(submit).toBeEnabled();
    await user.click(submit);
    await screen.findByText("谢谢你告诉我！");
    expect(lastBody()).toEqual({ met: "rescheduled", new_date: addDays(tomorrow, 2) });
  });

  it("选见了要答完三个才能提交", async () => {
    const { user } = renderApp(PAGE, "feedback");
    await user.click(await screen.findByRole("radio", { name: "见了" }));
    const submit = screen.getByRole("button", { name: "提交" });
    expect(submit).toBeDisabled();
    await user.click(radio("愿意"));
    expect(submit).toBeDisabled();
    await user.click(radio("不太一致"));
    expect(submit).toBeEnabled();
    await user.click(submit);
    await screen.findByText("谢谢你告诉我！");
    expect(lastBody()).toEqual({ met: "yes", meet_again: true, as_described: false });
  });

  it("从见了改成没见成时，只提交 met", async () => {
    const { user } = renderApp(PAGE, "feedback");
    await user.click(await screen.findByRole("radio", { name: "见了" }));
    await user.click(radio("愿意"));
    await user.click(radio("一致"));
    await user.click(radio("没见成"));
    await user.click(screen.getByRole("button", { name: "提交" }));
    await screen.findByText("谢谢你告诉我！");
    expect(lastBody()).toEqual({ met: "no" });
  });

  it("反馈提交后可以选择暂停", async () => {
    const { user, router } = renderApp(PAGE, "feedback");
    await user.click(await screen.findByRole("radio", { name: "没见成" }));
    await user.click(screen.getByRole("button", { name: "提交" }));
    expect(await screen.findByText("继续认识新的人，还是先暂停一下？")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "暂停" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(db.users.get("u_1")!.stage).toBe("paused");
    expect(await screen.findByText("匹配已暂停")).toBeInTheDocument();
  });

  it("反馈提交后选继续回首页，不暂停", async () => {
    const { user, router } = renderApp(PAGE, "feedback");
    await user.click(await screen.findByRole("radio", { name: "没见成" }));
    await user.click(screen.getByRole("button", { name: "提交" }));
    await user.click(await screen.findByRole("button", { name: "继续" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(db.users.get("u_1")!.stage).toBe("in_pool");
  });
});
