// 测试用：用假后端和内存路由渲染整个应用。
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { auth } from "../api/client";
import { makeQueryClient, Providers, routes } from "../App";
import { MOCK_TOKEN, resetMockDb, type Scenario } from "../mocks/db";

export function renderApp(path = "/", scenario: Scenario = "new_user",
  { loggedIn = true, setup }: { loggedIn?: boolean; setup?: () => void } = {}) {
  resetMockDb(scenario);
  setup?.();
  if (loggedIn) auth.set(MOCK_TOKEN);
  else auth.clear();
  const client = makeQueryClient();
  client.setDefaultOptions({ queries: { ...client.getDefaultOptions().queries, retry: false } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const user = userEvent.setup();
  const view = render(
    <Providers client={client}>
      <RouterProvider router={router} />
    </Providers>,
  );
  return { ...view, router, user, client };
}
