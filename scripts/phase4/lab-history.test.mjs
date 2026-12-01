import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import ts from "../../design/phase1/components/node_modules/typescript/lib/typescript.js";
import { analysisQuery } from "../../design/phase1/components/src/api/lab-analysis-query.ts";
import { latestRequest } from "../../design/phase1/components/src/api/latest-request.ts";
import { releaseActions } from "../../design/phase1/components/src/api/release-capabilities.ts";

test("saved run selectors show an absent seed without inventing one and preserve seed zero", () => {
  const source = readFileSync(
    new URL(
      "../../design/phase1/components/src/workspace/LabAnalysis.tsx",
      import.meta.url,
    ),
    "utf8",
  );
  const module = { exports: {} };
  const jsx = (type, props) => ({ type, props: props ?? {} });
  const react = {
    useState: (initial) => [
      typeof initial === "function" ? initial() : initial,
      () => {},
    ],
    useRef: (value) => ({ current: value }),
    useMemo: (work) => work(),
    useCallback: (work) => work,
    useEffect: () => {},
  };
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
      if (name === "react") return react;
      if (name === "react/jsx-runtime") return { jsx, jsxs: jsx };
      if (name === "../api/latest-request") return { latestRequest };
      if (name === "../api/lab-analysis-query") return { analysisQuery };
      if (name === "../api/release-capabilities") return { releaseActions };
      if (name === "../api/http")
        return {
          api: () => {
            throw Error("No API calls in label rendering control");
          },
        };
      return {};
    },
  });
  const runs = [{}, { seed: null }, { seed: 0 }, { seed: 17 }].map(
    (config, index) => ({
      id: `saved00${index}-literal`,
      state: "succeeded",
      world: null,
      total: 4,
      config: { mode: "analytics", ...config },
      manifest: {},
    }),
  );
  const tree = module.exports.default({
    runs,
    userId: "literal-reader",
    capabilities: {
      private_compute: false,
      frozen_world_ids: [],
      frozen_run_ids: [],
    },
  });
  function nodes(node) {
    if (Array.isArray(node)) return node.flatMap(nodes);
    return node && typeof node === "object"
      ? [node, ...nodes(node.props?.children)]
      : [];
  }
  for (const id of ["analysis-left", "analysis-right"]) {
    const select = nodes(tree).find((node) => node.props.id === id);
    assert.ok(select, `${id} is rendered`);
    assert.deepEqual(
      Array.from(select.props.children, (option) => option.props.children),
      [
        "saved000 · seed не задано · 4 попыток",
        "saved001 · seed не задано · 4 попыток",
        "saved002 · seed 0 · 4 попыток",
        "saved003 · seed 17 · 4 попыток",
      ],
    );
  }
});

test("older history pages cannot replace a newer run state and preserve saved selections", async () => {
  const { mergeSavedRuns } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  const newest = {
    id: "b",
    created_at: "2026-01-02T00:00:00Z",
    updated_at: "2026-01-04T00:00:00Z",
    state: "succeeded",
  };
  const older = {
    id: "a",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    state: "succeeded",
  };
  const result = mergeSavedRuns(
    [newest],
    [
      older,
      { ...newest, updated_at: "2026-01-03T00:00:00Z", state: "running" },
    ],
  );
  assert.deepEqual(result, [newest, older]);
  assert.deepEqual(mergeSavedRuns(result, [newest]), [newest, older]);
});

test("zero denominators stay unknown and known rates use the saved confusion counts", async () => {
  const { measuredRates } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  assert.deepEqual(
    measuredRates([
      [10, 0],
      [0, 0],
    ]),
    { precision: null, recall: null, fpr: 0 },
  );
  assert.deepEqual(
    measuredRates([
      [8, 2],
      [3, 7],
    ]),
    { precision: 7 / 9, recall: 0.7, fpr: 0.2 },
  );
  assert.deepEqual(
    measuredRates([
      [0, 0],
      [1, 4],
    ]),
    { precision: 1, recall: 0.8, fpr: null },
  );
});

test("unreadable confusion matrices stay unavailable instead of throwing or becoming zero counts", async () => {
  const { measuredRates } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  const unknownRates = { precision: null, recall: null, fpr: null };
  for (const value of [
    undefined,
    null,
    "INSUFFICIENT",
    {},
    [],
    [null, [1, 1]],
    [[1, 1], null],
    [
      [1, "1"],
      [1, 1],
    ],
    [[1, 1], [1]],
    [
      [1, -1],
      [1, 1],
    ],
    [
      [1, 0.5],
      [1, 1],
    ],
    [
      [1, NaN],
      [1, 1],
    ],
    [
      [1, Infinity],
      [1, 1],
    ],
    [
      [Number.MAX_SAFE_INTEGER, 1],
      [0, 0],
    ],
  ]) {
    assert.deepEqual(measuredRates(value), unknownRates);
  }
});

test("a flat saved matrix yields one unattributed card with only its four recorded rows", async () => {
  const { normalizeSavedMetrics, measuredRates } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  const payload = {
    quality_status: "INSUFFICIENT",
    confusion_matrix: [
      [1, 1],
      [1, 1],
    ],
  };
  const original = structuredClone(payload);
  const result = normalizeSavedMetrics(payload);
  assert.equal(result.detectors.length, 1);
  assert.equal(result.detectors[0].id, "saved");
  assert.equal(result.detectors[0].rows, 4);
  assert.equal(result.detectors[0].fraud_rows, 2);
  assert.equal(result.detectors[0].flagged_rows, 2);
  assert.equal(result.detectors[0].counts_source, "matrix");
  assert.equal(result.detectors[0].average_precision, null);
  assert.deepEqual(measuredRates(result.detectors[0].confusion_matrix), {
    precision: 0.5,
    recall: 0.5,
    fpr: 0.5,
  });
  assert.equal(result.quality_status, "INSUFFICIENT");
  assert.equal(result.format, "readable");
  assert.deepEqual(result.unreadable, []);
  assert.deepEqual(payload, original);
  result.detectors[0].confusion_matrix[0][0] = 9;
  assert.deepEqual(payload, original);
});

test("nested detector metrics keep their identities and valid counts while metadata never becomes a detector", async () => {
  const { normalizeSavedMetrics, measuredRates } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  const payload = {
    quality_status: "INSUFFICIENT",
    metadata: { rows: 999 },
    rules: {
      rows: 20,
      fraud_rows: 10,
      flagged_rows: 9,
      average_precision: 0.76,
      confusion_matrix: [
        [8, 2],
        [3, 7],
      ],
    },
    ml: {
      rows: 20,
      fraud_rows: 10,
      flagged_rows: 8,
      average_precision: 0.9,
      confusion_matrix: [
        [10, 0],
        [2, 8],
      ],
    },
  };
  const original = structuredClone(payload);
  const result = normalizeSavedMetrics(payload);
  assert.deepEqual(
    result.detectors.map((row) => row.id),
    ["rules", "ml"],
  );
  assert.equal(result.detectors[0].rows, 20);
  assert.equal(result.detectors[0].fraud_rows, 10);
  assert.equal(result.detectors[0].flagged_rows, 9);
  assert.equal(result.detectors[0].average_precision, 0.76);
  assert.equal(result.detectors[0].counts_source, "saved");
  assert.equal(result.detectors[0].counts_mismatch, false);
  assert.deepEqual(measuredRates(result.detectors[0].confusion_matrix), {
    precision: 7 / 9,
    recall: 0.7,
    fpr: 0.2,
  });
  assert.deepEqual(result.unreadable, []);
  assert.deepEqual(payload, original);
});

test("missing and damaged matrices remain unavailable, including a partially readable saved result", async () => {
  const { normalizeSavedMetrics } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  for (const value of [undefined, null, [], 42, "INSUFFICIENT"]) {
    const result = normalizeSavedMetrics(value);
    assert.deepEqual(result.detectors, []);
    assert.equal(result.format, "unreadable");
  }
  assert.equal(normalizeSavedMetrics({}).format, "empty");
  assert.equal(
    normalizeSavedMetrics({ quality_status: "INSUFFICIENT" }).format,
    "empty",
  );
  for (const matrix of [
    undefined,
    null,
    [[1, 1]],
    [
      [1, "1"],
      [1, 1],
    ],
    [
      [1, 1],
      [1, -1],
    ],
  ]) {
    const result = normalizeSavedMetrics({ confusion_matrix: matrix });
    assert.deepEqual(result.detectors, []);
    assert.deepEqual(result.unreadable, ["saved"]);
    assert.equal(result.format, "unreadable");
  }
  const partial = normalizeSavedMetrics({
    rules: {},
    ml: {
      confusion_matrix: [
        [1, 0],
        [0, 1],
      ],
    },
  });
  assert.deepEqual(
    partial.detectors.map((row) => row.id),
    ["ml"],
  );
  assert.deepEqual(partial.unreadable, ["rules"]);
});

test("counts and AP never come from unrelated rows or invalid saved fields", async () => {
  const { normalizeSavedMetrics } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  const payload = {
    rules: {
      rows: 999,
      fraud_rows: 0,
      flagged_rows: "2",
      average_precision: "0.9",
      confusion_matrix: [
        [1, 1],
        [1, 1],
      ],
    },
  };
  const metric = normalizeSavedMetrics(payload).detectors[0];
  assert.deepEqual(
    [metric.rows, metric.fraud_rows, metric.flagged_rows],
    [4, 2, 2],
  );
  assert.equal(metric.counts_source, "matrix");
  assert.equal(metric.counts_mismatch, true);
  assert.equal(metric.average_precision, null);
  assert.equal(payload.rules.rows, 999);
  for (const ap of [undefined, null, -1, 2, NaN, Infinity])
    assert.equal(
      normalizeSavedMetrics({
        confusion_matrix: [
          [1, 1],
          [1, 1],
        ],
        average_precision: ap,
      }).detectors[0].average_precision,
      null,
    );
});

test("sparse unknown arrays are not accepted as recorded confusion counts", async () => {
  const { measuredRates } =
    await import("../../design/phase1/components/src/api/lab-history.ts");
  for (const matrix of [Array(2), [Array(2), [1, 1]]])
    assert.deepEqual(measuredRates(matrix), {
      precision: null,
      recall: null,
      fpr: null,
    });
});
