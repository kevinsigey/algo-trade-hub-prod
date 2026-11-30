import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => "tok" }));

import { TradingToggle } from "@/components/TradingToggle";

afterEach(() => vi.restoreAllMocks());

it("turns auto-trading back on only after a confirm, and posts the switch", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ enabled: true }), { status: 200 }));
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<TradingToggle halted reason="paused_by_kevin" />);
  const sw = screen.getByRole("switch", { name: "Auto-trading" });
  expect(sw).toHaveAttribute("aria-checked", "false");
  fireEvent.click(sw);  // declined: nothing sent
  expect(fetchMock).not.toHaveBeenCalled();
  fireEvent.click(sw);
  await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "true"));
  await new Promise((r) => setTimeout(r, 20));
  expect(sw).toHaveAttribute("aria-checked", "true");  // the saved flip holds until the next report
  expect(confirm).toHaveBeenCalledTimes(2);
  const [url, init] = fetchMock.mock.calls[0];
  expect(String(url)).toContain("/api/kalshi-live/trading");
  expect(JSON.parse(String((init as RequestInit).body))).toEqual({ enabled: true });
  expect((init as RequestInit).headers).toMatchObject({ Authorization: "Bearer tok" });
});
