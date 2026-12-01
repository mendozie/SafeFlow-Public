import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import ts from "../../design/phase1/components/node_modules/typescript/lib/typescript.js";

// Execute the real JSX controls and App router. Replace effects/API/UI leaves,
// so these regressions need neither a running server nor a browser session.
function scenario({
  reduced = false,
  systemReduced = false,
  missing = false,
} = {}) {
  let hash = "#lab",
    subscribed = false,
    stateIndex = 0;
  const listeners = new Map(),
    targets = new Map(),
    scrolls = [];
  const window = {
    location: {
      get hash() {
        return hash;
      },
      set hash(value) {
        hash = value;
        listeners.get("hashchange")?.();
      },
    },
    addEventListener: (name, callback) => listeners.set(name, callback),
    removeEventListener: (name) => listeners.delete(name),
  };
  const document = {
    activeElement: null,
    getElementById(id) {
      if (missing) return null;
      if (!targets.has(id))
        targets.set(id, {
          id,
          tabIndex: undefined,
          hasAttribute(name) {
            return name === "tabindex" && this.tabIndex !== undefined;
          },
          focus(options) {
            if (this.hasAttribute("tabindex")) {
              document.activeElement = this;
              this.focusOptions = options;
            }
          },
          scrollIntoView(options) {
            scrolls.push({ id, ...options });
          },
        });
      return targets.get(id);
    },
  };
  const jsx = (type, props) => ({ type, props: props ?? {} });
  const react = {
    useState(initial) {
      const index = stateIndex++;
      return [
        index === 0
          ? {
              authenticated: true,
              user: { id: "demo", roles: ["client", "analyst", "researcher"] },
            }
          : initial,
        () => {},
      ];
    },
    useEffect() {},
    useLayoutEffect() {},
    useRef: (current) => ({ current }),
    useCallback: (callback) => callback,
    useSyncExternalStore(subscribe, snapshot) {
      if (!subscribed) {
        subscribe(() => {});
        subscribed = true;
      }
      return snapshot();
    },
  };
  function load(path) {
    const module = { exports: {} };
    const compiled = ts.transpileModule(
      readFileSync(new URL(path, import.meta.url), "utf8"),
      {
        compilerOptions: {
          jsx: ts.JsxEmit.ReactJSX,
          module: ts.ModuleKind.CommonJS,
          target: ts.ScriptTarget.ES2023,
        },
      },
    ).outputText;
    const dependencies = {
      react,
      "react/jsx-runtime": { jsx, jsxs: jsx },
      "./workspace/use-smooth-scroll": { useSmoothScroll() {} },
      "./workspace/draft-guard": { mayLeaveWorkspace: () => true },
      "./workspace/motion-preference": { isMotionReduced: () => reduced },
      "./motion-preference": { isMotionReduced: () => reduced },
    };
    const require = (name) => {
      if (name === "./api/payment-route")
        return load("../../design/phase1/components/src/api/payment-route.ts");
      if (name === "./lab-section-focus")
        return load(
          "../../design/phase1/components/src/workspace/lab-section-focus.ts",
        );
      return (
        dependencies[name] ??
        new Proxy(
          { __esModule: true },
          {
            get: (target, key) =>
              key === "__esModule"
                ? true
                : key === "default"
                  ? name
                  : `${name}:${key}`,
          },
        )
      );
    };
    runInNewContext(compiled, {
      module,
      exports: module.exports,
      require,
      window,
      document,
      matchMedia: () => ({ matches: systemReduced }),
      history: {
        replaceState: (_state, _title, value) => {
          hash = value;
        },
      },
    });
    return module.exports.default ?? module.exports;
  }
  const App = load("../../design/phase1/components/src/App.tsx");
  const Navigation = load(
    "../../design/phase1/components/src/workspace/LabSectionNavigation.tsx",
  );
  function descendants(node) {
    if (!node || typeof node !== "object") return [];
    return [
      node,
      ...[node.props?.children].flat(Infinity).flatMap(descendants),
    ];
  }
  const page = () => {
    stateIndex = 0;
    return descendants(App());
  };
  return {
    window,
    document,
    scrolls,
    targets,
    page,
    controls: (privateCompute) =>
      descendants(Navigation({ privateCompute })).filter((node) =>
        ["a", "button"].includes(node.type),
      ),
    activate(control, detail = 1) {
      let prevented = false;
      control.props.onClick?.({
        detail,
        preventDefault() {
          prevented = true;
        },
        currentTarget: { hash: control.props.href },
      });
      if (control.type === "a" && !prevented)
        window.location.hash = control.props.href;
    },
  };
}

test("every lab section activation stays on the lab route, scrolls and transfers focus", () => {
  for (const privateCompute of [false, true]) {
    const view = scenario();
    assert.equal(
      view.page().some((node) => node.type === "./workspace/LiveLab"),
      true,
    );
    const controls = view.controls(privateCompute);
    assert.equal(controls.length, privateCompute ? 4 : 3);
    for (const control of controls) {
      view.activate(control);
      assert.equal(
        view.page().some((node) => node.type === "./workspace/LiveLab"),
        true,
        control.props.children,
      );
      assert.equal(view.window.location.hash, "#lab");
      assert.equal(view.scrolls.at(-1).id, control.props["aria-controls"]);
      assert.equal(view.scrolls.at(-1).behavior, "smooth");
      assert.equal(
        view.document.activeElement.id,
        control.props["aria-controls"],
      );
      assert.equal(
        view.document.activeElement.focusOptions.preventScroll,
        true,
      );
      assert.equal(view.document.activeElement.tabIndex, -1);
    }
  }
});

test("native keyboard activation respects application and system reduced motion", () => {
  for (const settings of [{ reduced: true }, { systemReduced: true }]) {
    const view = scenario(settings);
    view.page();
    const control = view.controls(false)[1];
    assert.equal(control.type, "button");
    assert.equal(control.props.type, "button");
    view.activate(control, 0);
    assert.equal(view.window.location.hash, "#lab");
    assert.equal(
      view.page().some((node) => node.type === "./workspace/LiveLab"),
      true,
    );
    assert.equal(view.document.activeElement.id, "lab-analysis-sandbox");
    assert.equal(view.scrolls.at(-1).behavior, "instant");
  }
});

test("a missing section never changes route and an existing focus contract is preserved", () => {
  const missing = scenario({ missing: true });
  missing.page();
  missing.activate(missing.controls(false)[0]);
  assert.equal(missing.window.location.hash, "#lab");
  assert.equal(
    missing.page().some((node) => node.type === "./workspace/LiveLab"),
    true,
  );
  assert.equal(missing.scrolls.length, 0);

  const view = scenario();
  view.page();
  const target = view.document.getElementById("lab-analysis-comparison");
  target.tabIndex = 0;
  view.activate(view.controls(false)[0], 0);
  assert.equal(view.document.activeElement, target);
  assert.equal(target.tabIndex, 0);
  assert.equal(view.scrolls.at(-1).block, "start");
});
