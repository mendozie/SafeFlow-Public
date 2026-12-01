import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import ts from "../../design/phase1/components/node_modules/typescript/lib/typescript.js";

const workspace = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../design/phase1/components/src/workspace",
);
const savedRun = (id, state = "succeeded") => ({
  id,
  state,
  total: 4,
  position: 4,
  world: null,
  config: { mode: "analytics", seed: 17 },
  metrics: {},
  error: "",
  created_at: null,
  started_at: null,
  finished_at: null,
  updated_at: "2026-01-01T00:00:00Z",
  manifest: {},
});
const runs = [
  savedRun("run-first"),
  savedRun("run-second"),
  savedRun("run-third"),
  savedRun("run-paused", "paused"),
];
const counts = {
  counts: { tp: 1, fp: 1, fn: 1, tn: 1 },
  alerts: 2,
  unknown_labels: 0,
  rates: { precision: 0.5, recall: 0.5, false_positive_rate: 0.5 },
  denominators: { precision: 2, recall: 2, false_positive_rate: 2 },
};
const summary = (id) => ({
  run_id: id,
  generator: "saved.v1",
  data_role: "development",
  config: {},
  attempts: 4,
  fraud_attempts: 2,
  unknown_labels: 0,
  amount_minor_total: 400,
  days: {},
  amount_buckets: [],
  metrics: { rules: counts },
});

// Run the production components and their event handlers/effects. HTTP, DOM,
// timers and third-party UI leaves are the boundaries; no browser or compute.
function scenario({ failedRun = null, metrics = {}, savedRuns = runs } = {}) {
  const instances = new Map(),
    modules = new Map(),
    elements = new Map();
  const requests = [],
    scrolls = [],
    effects = [],
    timers = new Map();
  let current,
    dirty = true,
    tree;
  const storage = new Map();
  const document = {
    activeElement: null,
    documentElement: { dataset: {} },
    getElementById: (id) => elements.get(id) ?? null,
  };
  const sessionStorage = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  };
  const caps = {
    private_compute: false,
    frozen_world_ids: [],
    frozen_run_ids: [],
  };
  async function api(path, body) {
    requests.push({ path, body });
    assert.equal(
      body,
      undefined,
      "navigation must never submit a compute/write request",
    );
    const url = new URL(path, "http://local.test");
    if (path === "/api/session/")
      return { authenticated: true, user: { id: "reader" } };
    if (path === "/api/lab/")
      return {
        capabilities: caps,
        models: [],
        worlds: [],
        research_reports: [],
      };
    if (url.pathname === "/api/lab/runs/")
      return savedRuns.map((run) => ({ ...run, metrics }));
    if (url.pathname === "/api/lab/compare/")
      return {
        left: summary(url.searchParams.get("left")),
        right: summary(url.searchParams.get("right")),
        compatible: { generator: true, filter_basis: true },
        paired_events: false,
        filters: {},
        warnings: [],
      };
    const id = url.pathname.split("/")[4];
    if (url.pathname.endsWith("/passport/"))
      return {
        run_id: id,
        state: "succeeded",
        configured: {},
        manifest: {},
        warnings: [],
        actual: {
          attempts: 4,
          fraud_attempts: 2,
          unknown_labels: 0,
          by_scenario: {},
          by_legitimate_kind: {},
          amount_minor_total: 400,
          period: { from: null, to: null },
          unknown_signals: {},
          episodes: 0,
        },
        checks: {
          complete: true,
          hash_valid: true,
          hash_scope: "events_truth_assessments",
          aligned: true,
          structure_valid: true,
          problem_count: 0,
        },
        problem_events: [],
      };
    if (url.pathname.endsWith("/events/"))
      return { run_id: id, total: 4, selected: 4, rows: [], offset: 0 };
    if (failedRun === id) throw Error("Run cannot be read");
    const run = savedRuns.find((item) => item.id === id);
    if (run) return { ...run, metrics };
    throw Error(`Unexpected request: ${path}`);
  }
  const http = {
    api,
    apiResponse: async (path) => ({
      data: await api(path),
      headers: new Headers(),
    }),
    errorMessage: (cause) => cause.message,
    ApiError: class extends Error {},
  };
  function slot(initial) {
    const index = current.index++;
    if (!(index in current.slots))
      current.slots[index] =
        typeof initial === "function" ? initial() : initial;
    return [current.slots, index];
  }
  const changed = (before, after) =>
    !before ||
    !after ||
    before.length !== after.length ||
    after.some((value, index) => !Object.is(value, before[index]));
  const react = {
    useState(initial) {
      const [slots, index] = slot(initial);
      return [
        slots[index],
        (next) => {
          const value = typeof next === "function" ? next(slots[index]) : next;
          if (!Object.is(value, slots[index])) {
            slots[index] = value;
            dirty = true;
          }
        },
      ];
    },
    useRef(value) {
      const [slots, index] = slot(() => ({ current: value }));
      return slots[index];
    },
    useMemo(work, deps) {
      const [slots, index] = slot(null);
      if (!slots[index] || changed(slots[index].deps, deps))
        slots[index] = { deps, value: work() };
      return slots[index].value;
    },
    useCallback(work, deps) {
      return react.useMemo(() => work, deps);
    },
    useEffect(work, deps) {
      const [slots, index] = slot(null);
      if (!slots[index] || changed(slots[index].deps, deps)) {
        const previous = slots[index];
        slots[index] = { deps };
        effects.push(() => {
          previous?.cleanup?.();
          slots[index].cleanup = work();
        });
      }
    },
  };
  const jsx = (type, props) => ({ type, props: props ?? {} });
  function load(file) {
    if (modules.has(file)) return modules.get(file).exports;
    const module = { exports: {} };
    modules.set(file, module);
    const require = (name) => {
      if (name === "react") return react;
      if (name === "react/jsx-runtime")
        return { jsx, jsxs: jsx, Fragment: "fragment" };
      if (name.endsWith(".css")) return {};
      if (name === "lucide-react") return new Proxy({}, { get: () => "svg" });
      if (name.startsWith("@/components/ui/"))
        return new Proxy(
          {},
          {
            get: (_target, key) => {
              if (key === "Button") return "button";
              if (key === "NativeSelect") return "select";
              if (key === "NativeSelectOption") return "option";
              if (key === "Input") return "input";
              return String(key);
            },
          },
        );
      if (name.startsWith(".")) {
        const base = resolve(dirname(file), name);
        const path = [base, `${base}.ts`, `${base}.tsx`].find((item) =>
          existsSync(item),
        );
        if (path?.replaceAll("\\", "/").endsWith("/api/http.ts")) return http;
        if (path) return load(path);
      }
      throw Error(`Unexpected module: ${name}`);
    };
    const source = ts.transpileModule(readFileSync(file, "utf8"), {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.ReactJSX,
        target: ts.ScriptTarget.ES2023,
      },
    }).outputText;
    runInNewContext(source, {
      module,
      exports: module.exports,
      require,
      document,
      sessionStorage,
      localStorage: sessionStorage,
      window: {
        location: { hash: "#lab" },
        matchMedia: () => ({ matches: false }),
      },
      matchMedia: () => ({ matches: false }),
      setInterval(work) {
        const id = timers.size + 1;
        timers.set(id, work);
        return id;
      },
      clearInterval(id) {
        timers.delete(id);
      },
      AbortController,
      URL,
      URLSearchParams,
      Headers,
      queueMicrotask,
      console,
    });
    return module.exports;
  }
  function render(node, path = "root") {
    if (Array.isArray(node))
      return node.map((child, index) => render(child, `${path}/${index}`));
    if (!node || typeof node !== "object") return node;
    if (typeof node.type === "function") {
      const key = `${path}/${node.type.name}`;
      const instance = instances.get(key) ?? { slots: [] };
      instance.index = 0;
      instances.set(key, instance);
      const previous = current;
      current = instance;
      const child = node.type(node.props);
      current = previous;
      return render(child, key);
    }
    const children = render(node.props.children, `${path}/children`);
    if (node.props.id) {
      const id = node.props.id;
      if (!elements.has(id))
        elements.set(id, {
          id,
          tabIndex: node.props.tabIndex,
          hasAttribute(name) {
            return name === "tabindex" && this.tabIndex !== undefined;
          },
          focus() {
            document.activeElement = this;
          },
          scrollIntoView(options) {
            scrolls.push({ id, ...options });
          },
        });
    }
    if (node.props.ref && typeof node.props.ref === "object")
      node.props.ref.current = elements.get(node.props.id);
    return { ...node, props: { ...node.props, children } };
  }
  const Component = load(resolve(workspace, "LiveLab.tsx")).default;
  function nodes(node) {
    if (Array.isArray(node)) return node.flatMap(nodes);
    return node && typeof node === "object"
      ? [node, ...nodes(node.props.children)]
      : [];
  }
  function text(node) {
    if (Array.isArray(node)) return node.map(text).join("");
    return node && typeof node === "object"
      ? text(node.props.children)
      : String(node ?? "");
  }
  async function settle() {
    for (let round = 0; round < 24; round++) {
      if (dirty) {
        dirty = false;
        tree = render(jsx(Component, {}));
        for (const effect of effects.splice(0)) effect();
      }
      await Promise.resolve();
    }
  }
  return {
    settle,
    nodes: () => nodes(tree),
    text,
    requests,
    scrolls,
    document,
    async poll() {
      for (const work of [...timers.values()]) work();
      await settle();
    },
    find: (type, label, root = tree) =>
      nodes(root).find((node) => node.type === type && text(node) === label),
    async click(control) {
      assert.ok(control, "control exists");
      control.props.onClick();
      await settle();
    },
  };
}

test("opening a saved run reveals and focuses its result after rendering; polling does not steal focus", async () => {
  const view = scenario({
    metrics: {
      quality_status: "INSUFFICIENT",
      confusion_matrix: [
        [1, 1],
        [1, 1],
      ],
    },
  });
  await view.settle();
  await view.click(view.find("button", "run-seco"));
  assert.equal(view.document.activeElement?.id, "lab-selected-run");
  assert.equal(view.scrolls.at(-1)?.id, "lab-selected-run");
  const result = view
    .nodes()
    .find((node) => node.props.id === "lab-selected-run");
  assert.match(view.text(result), /Результат run-seco/);
  assert.match(view.text(result), /Сохранённая матрица/);
  assert.match(view.text(result), /4 попыток/);
  assert.match(view.text(result), /INSUFFICIENT/);
  assert.equal(
    view.nodes().filter((node) => node.props.className === "lab-detector-card")
      .length,
    1,
  );
  const scrollCount = view.scrolls.length;
  await view.poll();
  assert.equal(view.scrolls.length, scrollCount);
});

test("a completed run can be taken as A without replacing B or submitting compute", async () => {
  const view = scenario();
  await view.settle();
  const row = view
    .nodes()
    .find(
      (node) =>
        node.type === "TableRow" && view.text(node).startsWith("run-thir"),
    );
  await view.click(view.find("button", "Взять как А", row));
  assert.equal(
    view.nodes().find((node) => node.props.id === "analysis-left").props.value,
    "run-third",
  );
  assert.equal(
    view.nodes().find((node) => node.props.id === "analysis-right").props.value,
    "run-second",
  );
  const context = view
    .nodes()
    .find((node) => node.props["aria-label"] === "Выбранные запуски");
  assert.match(view.text(context), /А.*run-thir/);
  assert.match(view.text(context), /Б.*run-seco/);
  assert.equal(view.document.activeElement?.id, "lab-analysis-comparison");
  const paused = view
    .nodes()
    .find(
      (node) =>
        node.type === "TableRow" && view.text(node).startsWith("run-paus"),
    );
  assert.equal(view.find("button", "Взять как А", paused), undefined);
});

test("taking the already selected sole run as A preserves loaded comparison, passport and event review", async () => {
  const view = scenario({ savedRuns: [savedRun("run-single")] });
  await view.settle();
  function assertMaterials() {
    assert.equal(
      view.nodes().find((node) => node.props.id === "analysis-left").props
        .value,
      "run-single",
    );
    assert.equal(
      view.nodes().find((node) => node.props.id === "analysis-right").props
        .value,
      "run-single",
    );
    assert.ok(
      view.find("button", "Разобрать ошибки запуска А"),
      "comparison and its review action remain visible",
    );
    assert.ok(
      view
        .nodes()
        .find((node) => node.props.className === "lab-analysis-passport"),
      "saved passport remains available",
    );
    assert.ok(
      view.nodes().find((node) => node.props.id === "lab-analysis-events"),
      "current event slice remains available",
    );
  }
  assertMaterials();
  const before = view.requests.length;
  await view.click(view.find("button", "Взять как А"));
  assertMaterials();
  assert.equal(view.document.activeElement?.id, "lab-analysis-comparison");
  assert.equal(view.requests.length, before);
  const right = view.nodes().find((node) => node.props.id === "analysis-right");
  right.props.onChange({ target: { value: "run-single" } });
  await view.settle();
  assertMaterials();
  assert.equal(view.requests.length, before);
});

test("the FP/FN review route opens the current A slice and clearly states that it is not an error-only filter", async () => {
  const view = scenario();
  await view.settle();
  const before = view.requests.length;
  await view.click(view.find("button", "Разобрать ошибки запуска А"));
  assert.equal(view.document.activeElement?.id, "lab-analysis-events");
  assert.equal(view.requests.length, before);
  const table = view
    .nodes()
    .find((node) => node.props.id === "lab-analysis-events");
  assert.match(view.text(table), /весь текущий срез А/);
  assert.match(view.text(table), /отдельного фильтра FP\/FN нет/);
});

test("empty and unreadable saved metrics explain unavailable rates without inventing detector cards", async () => {
  for (const metrics of [
    null,
    {},
    { quality_status: "INSUFFICIENT" },
    {
      rules: {
        confusion_matrix: [
          [1, "1"],
          [1, 1],
        ],
      },
    },
  ]) {
    const view = scenario({ metrics });
    await view.settle();
    await view.click(view.find("button", "run-seco"));
    const result = view
      .nodes()
      .find((node) => node.props.id === "lab-selected-run");
    assert.match(view.text(result), /Доли недоступны|Доли не рассчитаны/);
    assert.equal(
      view
        .nodes()
        .filter((node) => node.props.className === "lab-detector-card").length,
      0,
    );
    assert.doesNotMatch(view.text(result), /Тревог нет/);
  }
});
