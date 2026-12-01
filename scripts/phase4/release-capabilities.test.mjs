import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import ts from "../../design/phase1/components/node_modules/typescript/lib/typescript.js";
import {
  accountWriteAllowed,
  releaseActions,
  savedModelDescription,
} from "../../design/phase1/components/src/api/release-capabilities.ts";

// Render production controls with UI primitives as JSX leaves.
function loadComponent(file, dependencies = {}) {
  const source = readFileSync(
    new URL(
      `../../design/phase1/components/src/workspace/${file}.tsx`,
      import.meta.url,
    ),
    "utf8",
  );
  const module = { exports: {} };
  const jsx = (type, props) => ({ type, props: props ?? {} });
  const code = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.ReactJSX,
    },
  }).outputText;
  runInNewContext(code, {
    module,
    exports: module.exports,
    require(name) {
      if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
      if (name === "../api/release-capabilities")
        return { accountWriteAllowed, releaseActions, savedModelDescription };
      if (name === "../api/http")
        return {
          api: () => {
            throw Error("No API call is allowed in this rendering control");
          },
        };
      return dependencies[name] ?? {};
    },
  });
  return module.exports;
}

function detectorCard({ execution = "rules_engineering", frozen = true } = {}) {
  const { BankDetectorCard } = loadComponent("LiveLab");
  const calls = [];
  const world = frozen ? "saved-b179" : "engineering";
  const tree = BankDetectorCard({
    overview: {
      execution_mode: execution,
      capabilities: {
        private_compute: execution === "private_research",
        world_writes: execution !== "saved_read",
        sandbox_rules: execution !== "saved_read",
        engineering_world_ids: ["engineering"],
        engineering_run_ids: [],
        frozen_world_ids: ["saved-b179"],
        frozen_run_ids: [],
      },
      worlds: [
        {
          id: world,
          name: frozen ? "B179" : "Учебный банк",
          clock: "2026-10-09T10:00:00Z",
          artifact_id: null,
          detector_mode: "rules",
        },
      ],
      models: [
        {
          artifact_id: "legacy-705-catalog",
          activation_allowed: false,
          feasible: null,
          threshold: 0.8049762032926083,
          reload_verified: false,
          features_version: "179",
        },
      ],
      research_reports: [],
    },
    world,
    model: "legacy-705-catalog",
    mode: "rules",
    busy: false,
    onWorldChange: (value) => calls.push(["world", value]),
    onModelChange: (value) => calls.push(["model", value]),
    onModeChange: (value) => calls.push(["mode", value]),
    onActivate: () => calls.push(["activate"]),
    onAdvance: () => calls.push(["advance"]),
  });
  return { tree, calls };
}

function nodes(tree) {
  if (Array.isArray(tree)) return tree.flatMap(nodes);
  if (tree && typeof tree === "object")
    return [tree, ...nodes(tree.props?.children)];
  return [];
}

function renderedText(tree) {
  if (Array.isArray(tree)) return tree.map(renderedText).join(" ");
  if (tree && typeof tree === "object")
    return renderedText(tree.props?.children);
  return typeof tree === "string" || typeof tree === "number"
    ? String(tree)
    : "";
}

test("frozen PRE world separates saved catalog from archived operation decisions", () => {
  for (const execution of ["saved_read", "rules_engineering"]) {
    const { tree } = detectorCard({ execution });
    const text = renderedText(tree);
    assert.match(text, /Архивный мир/);
    assert.match(text, /сохранённой карточке операции/);
    assert.match(text, /saved-b179/);
    assert.match(text, /Сохранённый каталог моделей/);
    assert.match(text, /ID модели:.*legacy-705-catalog/);
    assert.match(text, /допустимость.*не указана/);
    assert.doesNotMatch(text, /Детектор банка|Сейчас:|Применить детектор/);
    for (const id of ["bank-model", "bank-mode"])
      assert.equal(
        nodes(tree).some((node) => node.props.id === id),
        false,
      );
  }
});

test("enrolled engineering world explains rules-only operations independently of saved models", () => {
  const { tree, calls } = detectorCard({ frozen: false });
  const text = renderedText(tree);
  assert.match(text, /Учебный мир: только правила/);
  assert.match(text, /Сохранённые модели из каталога не используются/);
  assert.match(text, /ID мира:.*engineering/);
  assert.doesNotMatch(text, /Архивный мир|Сейчас:|Применить детектор/);
  for (const id of ["bank-model", "bank-mode"])
    assert.equal(
      nodes(tree).some((node) => node.props.id === id),
      false,
    );
  const advance = nodes(tree).find(
    (node) => renderedText(node).trim() === "Продвинуть время на 24 часа",
  );
  assert.equal(advance.props.disabled, false);
  advance.props.onClick();
  assert.deepEqual(calls, [["advance"]]);
});

test("private research retains detector controls and honors the frozen world write boundary", () => {
  for (const frozen of [false, true]) {
    const { tree, calls } = detectorCard({
      execution: "private_research",
      frozen,
    });
    const text = renderedText(tree);
    assert.match(text, /Детектор банка/);
    assert.match(text, /Сейчас:.*rules/);
    assert.doesNotMatch(
      text,
      /Архивный мир|Учебный мир: только правила|Сохранённый каталог моделей/,
    );
    for (const [id, value] of [
      ["bank-model", "next-model"],
      ["bank-mode", "ml"],
    ]) {
      const control = nodes(tree).find((node) => node.props.id === id);
      assert.equal(control.props.disabled, frozen);
      if (!frozen) control.props.onChange({ target: { value } });
    }
    const activate = nodes(tree).find(
      (node) => renderedText(node).trim() === "Применить детектор",
    );
    assert.equal(activate.props.disabled, frozen);
    if (!frozen) {
      activate.props.onClick();
      assert.deepEqual(calls, [
        ["model", "next-model"],
        ["mode", "ml"],
        ["activate"],
      ]);
    }
  }
});

test("account writes follow an explicit writable decision", () => {
  assert.equal(accountWriteAllowed({ writable: true }), true);
  assert.equal(accountWriteAllowed({ writable: false }), false);
});

test("missing or malformed account write permission denies new commands", () => {
  for (const account of [
    null,
    undefined,
    {},
    { writable: null },
    { writable: "true" },
  ]) {
    assert.equal(accountWriteAllowed(account), false);
  }
});

test("credit refresh stays readable except during pending commands and retry requires writable access", () => {
  let state;
  const { default: CreditWorkspace } = loadComponent("CreditWorkspace", {
    react: {
      useState: (initial) => [typeof initial === "function" ? initial() : initial, () => {}],
      useEffect() {},
      useSyncExternalStore: () => state,
    },
    "../api/credit-controller": { createCreditController: () => ({}) },
  });
  for (const writable of [undefined, false, true]) {
    for (const pending of [false, true]) {
      state = { card: null, pending, loading: false, busy: false };
      const tree = CreditWorkspace({
        user: { id: "user" },
        account: { id: "account", writable },
      });
      const buttons = nodes(tree).filter((node) => typeof node.props.onClick === "function");
      const button = (label) => buttons.find((node) => renderedText(node).includes(label));
      assert.equal(button("Обновить карту").props.disabled, pending);
      assert.equal(button("Открыть предложение").props.disabled, pending || writable !== true);
      if (pending)
        assert.equal(button("Уточнить результат").props.disabled, writable !== true);
    }
  }
});

test("missing or saved capabilities never advertise a mutation", () => {
  assert.deepEqual(releaseActions(null, "world", "run"), {
    privateCompute: false,
    worldWrite: false,
    runWrite: false,
    sandboxRules: false,
  });
  assert.deepEqual(
    releaseActions({ private_compute: false }, "world", "run"),
    releaseActions(null, "", ""),
  );
});

test("engineering actions require explicit capability and exact enrolled identity", () => {
  const caps = {
    private_compute: false,
    world_writes: true,
    sandbox_rules: true,
    engineering_world_ids: ["world"],
    engineering_run_ids: ["run"],
    frozen_world_ids: [],
    frozen_run_ids: [],
  };
  assert.deepEqual(releaseActions(caps, "world", "run", "world"), {
    privateCompute: false,
    worldWrite: true,
    runWrite: true,
    sandboxRules: true,
  });
  assert.deepEqual(releaseActions(caps, "frozen", "other-owner", null), {
    privateCompute: false,
    worldWrite: false,
    runWrite: false,
    sandboxRules: false,
  });
  assert.equal(
    releaseActions({ ...caps, sandbox_rules: false }, "world", "run", "world")
      .sandboxRules,
    false,
  );
  assert.deepEqual(
    releaseActions(
      { private_compute: true, frozen_world_ids: [], frozen_run_ids: [] },
      "",
      "",
      null,
    ),
    {
      privateCompute: true,
      worldWrite: false,
      runWrite: false,
      sandboxRules: false,
    },
  );
});

test("frozen world and run identities deny private actions independently of the selected bank world", () => {
  const caps = {
    private_compute: true,
    frozen_world_ids: ["saved-world"],
    frozen_run_ids: ["saved-run"],
  };
  assert.equal(
    releaseActions(caps, "new-world", "new-run", null).worldWrite,
    true,
  );
  assert.equal(
    releaseActions(caps, "new-world", "new-run", null).runWrite,
    true,
  );
  assert.equal(
    releaseActions(caps, "saved-world", "new-run", "new-world").worldWrite,
    false,
  );
  assert.equal(
    releaseActions(caps, "new-world", "saved-run", "new-world").sandboxRules,
    false,
  );
  assert.equal(
    releaseActions(caps, "new-world", "new-run", "saved-world").sandboxRules,
    false,
  );
  assert.equal(
    releaseActions(caps, "saved-world", "new-run", "new-world").runWrite,
    true,
  );
  assert.equal(
    releaseActions(caps, "new-world", "new-run", "saved-world").runWrite,
    false,
  );
  assert.equal(releaseActions(caps, "new-world", "new-run").runWrite, false);
  assert.equal(releaseActions(caps, "", "", null).worldWrite, false);
  assert.equal(releaseActions(caps, "new-world", "", null).runWrite, false);
  assert.equal(
    releaseActions({ private_compute: true }, "new-world", "new-run", null)
      .worldWrite,
    false,
  );
  assert.equal(
    releaseActions({ private_compute: true }, "new-world", "new-run", null)
      .runWrite,
    false,
  );
});

test("metadata preserves a saved threshold without inventing feasibility or reload", () => {
  const text = savedModelDescription(
    {
      features_version: "179",
      model_status: "saved_metadata",
      feasible: null,
      threshold: 0.8049762032926083,
      reload_verified: false,
    },
    true,
  );
  assert.match(text, /0\.8049762032926083/);
  assert.match(text, /допустимость.*не указана/);
  assert.match(text, /не выполнялась/);
  assert.doesNotMatch(text, /порога нет/);
  assert.match(
    savedModelDescription({
      feasible: false,
      threshold: 0.99,
      reload_verified: true,
    }),
    /Допустимый порог не найден/,
  );
});

test("an unverified private load does not claim that no loading was attempted", () => {
  const model = {
    features_version: null,
    model_status: "pipeline_unavailable",
    feasible: null,
    threshold: null,
    reload_verified: false,
  };
  const text = savedModelDescription(model, false);
  assert.doesNotMatch(text, /не выполнялась|показаны сохранённые метаданные/);
  assert.match(text, /загрузка не подтверждена/);
  assert.doesNotMatch(savedModelDescription(model), /не выполнялась/);
});
