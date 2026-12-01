import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { DropDetailsPage } from "./DropDetailsPage";

const mockedUseToast = vi.fn();
const mockedApiFetch = vi.fn();
const toastSpies = { showError: vi.fn(), showSuccess: vi.fn() };

vi.mock("../context/ToastContext", () => ({
  useToast: () => mockedUseToast(),
}));

vi.mock("../lib/api", () => ({
  ApiError: class ApiError extends Error {},
  apiFetch: (...args: unknown[]) => mockedApiFetch(...args),
}));

interface MockPromptHistoryEntry {
  role: string;
  content: string;
}

interface MockDropDetails {
  id: string;
  user_id: string;
  name: string;
  description: string;
  vibe: string;
  drop_date: string;
  generated_html: string | null;
  prompt_history: MockPromptHistoryEntry[];
  status: "draft" | "published";
  live_version_number: number | null;
  created_at: string;
  updated_at: string;
}

interface MockVersionSummary {
  version_number: number;
  prompt: string;
  created_at: string;
  is_current: boolean;
  is_live: boolean;
}

interface MockVersionDetail extends MockVersionSummary {
  html: string;
}

interface MockRequestInit {
  method?: string;
  body?: string;
}

type MockHandler = (init: MockRequestInit | undefined) => unknown;

function createDrop(overrides: Partial<MockDropDetails> = {}): MockDropDetails {
  return {
    id: "drop-1",
    user_id: "user-1",
    name: "Moonfall Runner",
    description: "Limited release performance shoe with cinematic launch visuals.",
    vibe: "cyberpunk",
    drop_date: "2026-04-01T12:00:00.000Z",
    generated_html: null,
    prompt_history: [],
    status: "draft",
    live_version_number: null,
    created_at: "2026-03-18T12:00:00.000Z",
    updated_at: "2026-03-18T12:00:00.000Z",
    ...overrides,
  };
}

function createVersion(overrides: Partial<MockVersionSummary> = {}): MockVersionSummary {
  return {
    version_number: 1,
    prompt: "Create the first draft.",
    created_at: "2026-04-01T10:00:00.000Z",
    is_current: false,
    is_live: false,
    ...overrides,
  };
}

function mockApi(routes: Record<string, MockHandler>) {
  mockedApiFetch.mockImplementation((path: string, init: MockRequestInit | undefined) => {
    const key = `${(init?.method ?? "GET").toUpperCase()} ${path}`;
    const handler = routes[key];

    if (!handler) {
      return Promise.reject(new Error(`Unexpected request: ${key}`));
    }

    return Promise.resolve(handler(init));
  });
}

function renderPage() {
  render(
    <MemoryRouter initialEntries={["/drops/drop-1"]}>
      <Routes>
        <Route path="/drops/:id" element={<DropDetailsPage />} />
        <Route path="/dashboard" element={<div>Dashboard Screen</div>} />
      </Routes>
    </MemoryRouter>
  );
}

describe("DropDetailsPage", () => {
  beforeEach(() => {
    mockedApiFetch.mockReset();
    mockedUseToast.mockReset();
    toastSpies.showError.mockReset();
    toastSpies.showSuccess.mockReset();

    mockedUseToast.mockReturnValue(toastSpies);
  });

  it("keeps the empty preview and primary actions usable before any HTML exists", async () => {
    mockApi({
      "GET /drops/drop-1": () => createDrop(),
      "GET /drops/drop-1/versions": () => [],
    });

    renderPage();

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1");
    });

    expect(screen.getByRole("button", { name: "Generate" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Desktop" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    expect(screen.getByRole("button", { name: "Compare" })).toBeDisabled();
    expect(screen.getByText("First render pending")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open public page" })).toHaveAttribute(
      "href",
      expect.stringContaining("/drops/drop-1/public")
    );
    expect(screen.getByText("Generation activity")).toBeInTheDocument();
    expect(screen.getAllByText("Ready for first render").length).toBeGreaterThan(0);
    expect(
      screen.getByText(/generated programmatically by a runtime agent connected to codex/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Last updated")).toBeInTheDocument();
    await waitFor(() => {
      expect(
        screen.getByText(
          "No page versions yet. Generate the first landing page to start the history."
        )
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Hide details" }));

    expect(screen.getByRole("button", { name: "Show details" })).toBeInTheDocument();
    expect(screen.queryByText("Latest prompt")).not.toBeInTheDocument();
  });

  it("shows the latest prompt and earlier prompts after a successful iteration", async () => {
    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
          prompt_history: [{ role: "user", content: "Create the first draft." }],
        }),
      "GET /drops/drop-1/versions": () => [],
      "POST /drops/drop-1/generate": () => ({
        html: "<html><body>Updated</body></html>",
        prompt_used: "Make the countdown feel bigger.",
      }),
    });

    renderPage();

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1");
    });

    fireEvent.click(screen.getByRole("button", { name: "Mobile" }));
    expect(screen.getByRole("button", { name: "Mobile" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    fireEvent.change(screen.getByPlaceholderText(/make the countdown bigger/i), {
      target: { value: "Make the countdown feel bigger." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Iterate" }));

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1/generate", {
        method: "POST",
        body: JSON.stringify({ prompt: "Make the countdown feel bigger." }),
      });
    });

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Compare" })).toHaveAttribute(
        "aria-pressed",
        "true"
      );
    });

    expect(screen.getByText("Latest draft ready")).toBeInTheDocument();
    expect(screen.getByText("Latest prompt")).toBeInTheDocument();
    expect(screen.getByText("Make the countdown feel bigger.")).toBeInTheDocument();
    expect(screen.getByText("Previous prompts")).toBeInTheDocument();
    expect(screen.getByText("Create the first draft.")).toBeInTheDocument();
    expect(screen.getByText("Previous version")).toBeInTheDocument();
    expect(screen.getByText("Current version")).toBeInTheDocument();
    expect(screen.getByTitle("Moonfall Runner previous preview")).toBeInTheDocument();
    expect(screen.getByTitle("Moonfall Runner current preview")).toBeInTheDocument();
  });

  it("shows a launch-success banner after publishing", async () => {
    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
        }),
      "GET /drops/drop-1/versions": () => [],
      "POST /drops/drop-1/publish": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
          status: "published",
        }),
    });

    renderPage();

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1");
    });

    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1/publish", {
        method: "POST",
      });
    });

    expect(screen.getByText("Launch is live")).toBeInTheDocument();
    expect(screen.getByText("The public drop page is now live.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy public URL" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Open public page" })[0]).toHaveAttribute(
      "href",
      expect.stringContaining("/drops/drop-1/public")
    );
  });

  it("deletes the drop and returns to the dashboard", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    mockApi({
      "GET /drops/drop-1": () => createDrop(),
      "GET /drops/drop-1/versions": () => [],
      "DELETE /drops/drop-1": () => undefined,
    });

    renderPage();

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1");
    });

    fireEvent.click(screen.getByRole("button", { name: "Delete drop" }));

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1", {
        method: "DELETE",
      });
    });

    await waitFor(() => {
      expect(screen.getByText("Dashboard Screen")).toBeInTheDocument();
    });

    confirmSpy.mockRestore();
  });

  it("lists each version with its number, prompt and current marker", async () => {
    const versions = [
      createVersion({ version_number: 1, prompt: "Create the first draft." }),
      createVersion({
        version_number: 2,
        prompt: "Bring the countdown forward.",
        is_current: true,
      }),
    ];

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({ generated_html: "<html><body>Current page</body></html>" }),
      "GET /drops/drop-1/versions": () => versions,
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("2 versions")).toBeInTheDocument();
    });

    expect(screen.getByText("Version 1")).toBeInTheDocument();
    expect(screen.getByText("Version 2")).toBeInTheDocument();
    expect(screen.getByText("Create the first draft.")).toBeInTheDocument();
    expect(screen.getByText("Bring the countdown forward.")).toBeInTheDocument();
    expect(screen.getByTitle("Bring the countdown forward.")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restore version 1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restore version 2" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Version 2 / }));

    expect(screen.queryByText(/not the current page/)).not.toBeInTheDocument();
    expect(mockedApiFetch).not.toHaveBeenCalledWith("/drops/drop-1/versions/2");
  });

  it("previews an older version with a not-current banner", async () => {
    const versions = [
      createVersion({ version_number: 1, prompt: "Create the first draft." }),
      createVersion({ version_number: 2, prompt: "Bring the countdown forward.", is_current: true }),
    ];

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({ generated_html: "<html><body>Current page</body></html>" }),
      "GET /drops/drop-1/versions": () => versions,
      "GET /drops/drop-1/versions/1": () => ({
        ...versions[0],
        html: "<html><body>Version one page</body></html>",
      }),
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("Version 1")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Version 1 / }));

    await waitFor(() => {
      expect(
        screen.getByText("Viewing version 1, not the current page")
      ).toBeInTheDocument();
    });

    expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1/versions/1");
    expect(screen.getByTitle("Moonfall Runner version 1 preview")).toHaveAttribute(
      "srcdoc",
      "<html><body>Version one page</body></html>"
    );

    fireEvent.click(screen.getByRole("button", { name: "Back to current page" }));

    expect(
      screen.queryByText("Viewing version 1, not the current page")
    ).not.toBeInTheDocument();
    expect(screen.getByTitle("Moonfall Runner generated preview")).toHaveAttribute(
      "srcdoc",
      "<html><body>Current page</body></html>"
    );
  });

  it("restores an older version, refetches and clears the banner", async () => {
    const currentHtml = "<html><body>Current page</body></html>";
    const earlierHtml = "<html><body>Version one page</body></html>";
    const versionOne = createVersion({ version_number: 1, prompt: "Create the first draft." });
    const versionTwo = createVersion({
      version_number: 2,
      prompt: "Bring the countdown forward.",
      is_current: true,
    });
    let dropHtml = currentHtml;
    let versionsResponse = [versionOne, versionTwo];

    mockApi({
      "GET /drops/drop-1": () => createDrop({ generated_html: dropHtml }),
      "GET /drops/drop-1/versions": () => versionsResponse,
      "GET /drops/drop-1/versions/1": () => ({ ...versionOne, html: earlierHtml }),
      "POST /drops/drop-1/versions/1/restore": () => {
        dropHtml = earlierHtml;
        versionsResponse = [
          versionOne,
          versionTwo,
          createVersion({
            version_number: 3,
            prompt: "Create the first draft.",
            is_current: true,
          }),
        ];
        return {
          ...createVersion({ version_number: 3, prompt: "Create the first draft.", is_current: true }),
          html: earlierHtml,
        };
      },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("2 versions")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Version 1 / }));
    await waitFor(() => {
      expect(
        screen.getByText("Viewing version 1, not the current page")
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Restore version 1" }));

    await waitFor(() => {
      expect(mockedApiFetch).toHaveBeenCalledWith("/drops/drop-1/versions/1/restore", {
        method: "POST",
      });
    });

    await waitFor(() => {
      expect(
        screen.queryByText("Viewing version 1, not the current page")
      ).not.toBeInTheDocument();
    });

    expect(toastSpies.showSuccess).toHaveBeenCalledWith({
      title: "Version restored",
      description: "Version 1 is now the current page, stored as version 3.",
    });
    await waitFor(() => {
      expect(screen.getByText("3 versions")).toBeInTheDocument();
    });
    expect(screen.getByTitle("Moonfall Runner generated preview")).toHaveAttribute(
      "srcdoc",
      earlierHtml
    );
  });

  it("marks the live version and warns when the live version is not the current one", async () => {
    const versions = [
      createVersion({ version_number: 1, prompt: "Create the first draft." }),
      createVersion({ version_number: 2, prompt: "Bring the countdown forward.", is_live: true }),
      createVersion({ version_number: 3, prompt: "Try a midnight palette.", is_current: true }),
    ];

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Current page</body></html>",
          status: "published",
          live_version_number: 2,
        }),
      "GET /drops/drop-1/versions": () => versions,
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("3 versions")).toBeInTheDocument();
    });

    expect(screen.getByText("Live")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(
      screen.getByText(
        "The live page is version 2. You're editing version 3. Publish to update it."
      )
    ).toBeInTheDocument();
  });

  it("hides the live mismatch notice when the live version is the current one", async () => {
    const versions = [
      createVersion({ version_number: 1, prompt: "Create the first draft." }),
      createVersion({
        version_number: 2,
        prompt: "Bring the countdown forward.",
        is_current: true,
        is_live: true,
      }),
    ];

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Current page</body></html>",
          status: "published",
          live_version_number: 2,
        }),
      "GET /drops/drop-1/versions": () => versions,
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByText("2 versions")).toBeInTheDocument();
    });

    expect(screen.queryByText(/The live page is version/)).not.toBeInTheDocument();
  });

  it("labels the publish button from live_version_number", async () => {
    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
          live_version_number: null,
        }),
      "GET /drops/drop-1/versions": () => [],
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Publish" })).toBeEnabled();
    });

    cleanup();

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
          status: "published",
          live_version_number: 1,
        }),
      "GET /drops/drop-1/versions": () => [],
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Republish" })).toBeEnabled();
    });
  });

  it("refreshes the version list after publishing so the live marker and notice update", async () => {
    let versionsResponse = [
      createVersion({ version_number: 1, prompt: "Create the first draft.", is_current: true }),
    ];

    mockApi({
      "GET /drops/drop-1": () =>
        createDrop({
          generated_html: "<html><body>Original</body></html>",
          live_version_number: null,
        }),
      "GET /drops/drop-1/versions": () => versionsResponse,
      "POST /drops/drop-1/publish": () => {
        versionsResponse = [
          createVersion({
            version_number: 1,
            prompt: "Create the first draft.",
            is_current: true,
            is_live: true,
          }),
        ];
        return createDrop({
          generated_html: "<html><body>Original</body></html>",
          status: "published",
          live_version_number: 1,
        });
      },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Publish" })).toBeEnabled();
    });
    expect(screen.queryByText("Live")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    await waitFor(() => {
      expect(screen.getByText("Live")).toBeInTheDocument();
    });

    expect(screen.getByRole("button", { name: "Republish" })).toBeInTheDocument();
    expect(screen.queryByText(/The live page is version/)).not.toBeInTheDocument();
  });
});
