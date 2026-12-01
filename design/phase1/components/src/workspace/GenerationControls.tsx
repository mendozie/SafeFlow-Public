import { useEffect, useRef, useState } from "react"
import { api, errorMessage } from "../api/http"
import { generationCommand } from "../api/generation-command"
import {
  applyBuiltinScenario,
  copyGenerationConfig,
  fractionFromPercent,
  percentFromFraction,
  plannedMechanisms,
} from "../api/generation-config"
import type { GenerationConfig } from "../api/generation-config"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"

type Presets = {
  builtins: { name: string; config: Partial<GenerationConfig> }[]
  saved: { id: string; name: string; config: GenerationConfig }[]
}
type SourceRun = {
  id: string
  state: string
  config: {
    seed: number
    mode: string
    fraud_scenario?: string
    n?: number
    fraud_ratio?: string
    duration_days?: number
    clients?: number
    ato_fraction?: string | null
  }
}
const initial: GenerationConfig = {
  n: 300,
  seed: 42,
  fraud_ratio: "0.05",
  duration_days: 30,
  clients: 30,
  fraud_scenario: "mixed",
  ato_fraction: "0.5",
}

export default function GenerationControls({
  actor,
  onCreated,
  runs = [],
}: {
  actor: string
  onCreated: () => Promise<void>
  runs?: SourceRun[]
}) {
  const [command] = useState(() =>
    generationCommand(sessionStorage, actor, (path, body) => api(path, body))
  )
  const [config, setConfig] = useState<GenerationConfig>(() =>
    copyGenerationConfig(
      (command.pending?.input.config as Record<string, unknown> | undefined) ??
        initial,
      initial
    )
  )
  const [atoPercent, setAtoPercent] = useState(() =>
    percentFromFraction(config.ato_fraction)
  )
  const [builtinSelection, setBuiltinSelection] = useState("")
  const [presets, setPresets] = useState<Presets>({ builtins: [], saved: [] })
  const [name, setName] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [pending, setPending] = useState(Boolean(command.pending))
  const [parameter, setParameter] = useState("fraud_ratio")
  const [values, setValues] = useState("0.01, 0.05")
  const [seeds, setSeeds] = useState("42, 43")
  const working = useRef(false)
  useEffect(() => {
    const abort = new AbortController()
    api<Presets>("/api/lab/generation/presets/", undefined, abort.signal)
      .then(setPresets)
      .catch((cause) => {
        if (!abort.signal.aborted) setError(errorMessage(cause))
      })
    return () => abort.abort()
  }, [])
  const change = (key: keyof GenerationConfig, value: string | number) => {
    setConfig((old) => ({ ...old, [key]: value }))
    setNotice("")
  }
  const adopt = (next: GenerationConfig) => {
    setConfig(next)
    setAtoPercent(percentFromFraction(next.ato_fraction))
    setBuiltinSelection("")
    setNotice("")
  }
  const prepared = (): GenerationConfig => ({
    ...config,
    ato_fraction:
      config.fraud_scenario === "mixed"
        ? fractionFromPercent(atoPercent)
        : null,
  })
  async function act(work: () => Promise<unknown>, message: string) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setError("")
    setNotice("")
    try {
      await work()
      setNotice(message)
      await onCreated()
    } catch (cause) {
      setError(errorMessage(cause))
    } finally {
      setPending(Boolean(command.pending))
      setBusy(false)
      working.current = false
    }
  }
  let planned: ReturnType<typeof plannedMechanisms> | null = null
  try {
    planned = plannedMechanisms(prepared())
  } catch {
    /* Show validation next to the field before submission. */
  }
  const generatedRuns = runs.filter(
    (run) =>
      run.state === "succeeded" && typeof run.config.fraud_scenario === "string"
  )
  const disabled = busy || pending
  return (
    <Card id="generation-controls">
      <CardHeader>
        <CardTitle>Настроить генерацию</CardTitle>
        <CardDescription>
          Выберите механизм и сначала проверьте небольшую пробу. Сохранённые
          результаты доступны ниже для сравнения.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {error && (
          <Alert role="alert">
            <AlertTitle>Действие не подтверждено</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {pending && (
          <Alert>
            <AlertTitle>Уточните предыдущий запуск</AlertTitle>
            <AlertDescription>
              Запрос сохранён. Повтор использует те же параметры и не создаёт
              второй запуск.
            </AlertDescription>
            <Button
              disabled={busy}
              onClick={() =>
                void act(() => command.retry(), "Предыдущий запуск найден.")
              }
            >
              Уточнить результат
            </Button>
          </Alert>
        )}
        {notice && <p role="status">{notice}</p>}
        <FieldGroup className="live-lab-form-grid">
          <Field>
            <FieldLabel htmlFor="generation-builtin">
              Готовый сценарий
            </FieldLabel>
            <NativeSelect
              id="generation-builtin"
              value={builtinSelection}
              disabled={disabled}
              onChange={(event) => {
                if (event.target.value === "") return
                const selected = presets.builtins[Number(event.target.value)]
                if (!selected) return
                const scenario = selected.config.fraud_scenario
                if (scenario) {
                  adopt(applyBuiltinScenario(config, scenario))
                  setBuiltinSelection(event.target.value)
                }
              }}
            >
              <NativeSelectOption value="">
                Выберите сценарий
              </NativeSelectOption>
              {presets.builtins.map((preset, index) => (
                <NativeSelectOption key={preset.name} value={String(index)}>
                  {preset.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
            <FieldDescription>
              Меняет механизм; масштаб, seed и период остаются в форме.
              Сохранённый запуск не изменяется.
            </FieldDescription>
          </Field>
        </FieldGroup>
        <FieldGroup className="live-lab-form-grid">
          <Field>
            <FieldLabel htmlFor="generation-mechanism">
              Мошеннический сценарий
            </FieldLabel>
            <NativeSelect
              id="generation-mechanism"
              value={config.fraud_scenario}
              disabled={disabled}
              onChange={(e) => {
                const scenario = e.target
                  .value as GenerationConfig["fraud_scenario"]
                adopt({
                  ...config,
                  fraud_scenario: scenario,
                  ato_fraction:
                    scenario === "mixed"
                      ? (config.ato_fraction ?? "0.5")
                      : null,
                })
              }}
            >
              <NativeSelectOption value="mixed">
                Смешанный поток
              </NativeSelectOption>
              <NativeSelectOption value="ato">
                Захват аккаунта
              </NativeSelectOption>
              <NativeSelectOption value="social_engineering">
                Перевод под влиянием обмана
              </NativeSelectOption>
            </NativeSelect>
            <FieldDescription>
              Обычные переводы остаются в каждом сценарии. Выбор задаёт механизм
              мошеннических попыток.
            </FieldDescription>
          </Field>
          {config.fraud_scenario === "mixed" && (
            <Field data-invalid={planned === null}>
              <FieldLabel htmlFor="generation-ato-share">
                Доля ATO среди мошеннических попыток, %
              </FieldLabel>
              <Input
                id="generation-ato-share"
                type="number"
                inputMode="decimal"
                min="0"
                max="100"
                step="0.01"
                value={atoPercent}
                disabled={disabled}
                aria-invalid={planned === null}
                placeholder="Историческая смесь"
                onChange={(event) => {
                  setAtoPercent(event.target.value)
                  setNotice("")
                }}
              />
              <FieldDescription>
                От 0 до 100%. Пустое поле сохраняет прежний режим чередования
                без указанной доли. Общая доля мошеннических попыток задаётся
                отдельно.
              </FieldDescription>
              {planned === null && (
                <p role="alert">
                  Введите число от 0 до 100 с точностью до 0,01% или оставьте
                  поле пустым.
                </p>
              )}
            </Field>
          )}
          <Field>
            <FieldLabel htmlFor="generation-n">Количество попыток</FieldLabel>
            <Input
              id="generation-n"
              type="number"
              min={1}
              max={30000}
              value={config.n}
              disabled={disabled}
              onChange={(e) => change("n", Number(e.target.value))}
            />
            <FieldDescription>
              До 30 000 для полного набора. Проба создаёт отдельный набор до 500
              попыток; это не первые строки полного набора.
            </FieldDescription>
          </Field>
          <Field>
            <FieldLabel htmlFor="generation-fraud">
              Доля мошеннических попыток
            </FieldLabel>
            <NativeSelect
              id="generation-fraud"
              value={config.fraud_ratio}
              disabled={disabled}
              onChange={(e) => change("fraud_ratio", e.target.value)}
            >
              {["0", "0.01", "0.05", "0.1"].map((value) => (
                <NativeSelectOption key={value} value={value}>
                  {Number(value) * 100}%
                </NativeSelectOption>
              ))}
            </NativeSelect>
            <FieldDescription>
              По настройкам: {planned?.fraud ?? "проверьте настройки"} из{" "}
              {config.n} попыток после округления.
              {planned?.ato !== null &&
                planned?.ato !== undefined &&
                ` Среди них ATO: ${planned.ato}, APP: ${planned.app}.`}
              {planned?.ato === null &&
                " Для исторической смеси точная доля ATO здесь не задана."}{" "}
              Это состав данных, а не доля обнаруженного мошенничества.
            </FieldDescription>
          </Field>
        </FieldGroup>
        <details>
          <summary>Подробные параметры: период, участники и seed</summary>
          <FieldGroup className="live-lab-form-grid">
            <Field>
              <FieldLabel htmlFor="generation-days">
                Продолжительность, дней
              </FieldLabel>
              <Input
                id="generation-days"
                type="number"
                min={1}
                max={365}
                value={config.duration_days}
                disabled={disabled}
                onChange={(e) =>
                  change("duration_days", Number(e.target.value))
                }
              />
              <FieldDescription>
                При том же числе попыток больший период уменьшает плотность
                потока. Влияние на тревоги покажет опыт.
              </FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="generation-clients">Участники</FieldLabel>
              <Input
                id="generation-clients"
                type="number"
                min={2}
                max={300}
                value={config.clients}
                disabled={disabled}
                onChange={(e) => change("clients", Number(e.target.value))}
              />
              <FieldDescription>
                Больше участников - меньше истории у отдельного отправителя при
                прежнем масштабе.
              </FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="generation-seed">
                Seed для повторения
              </FieldLabel>
              <Input
                id="generation-seed"
                type="number"
                min={0}
                max={2147483647}
                value={config.seed}
                disabled={disabled}
                onChange={(e) => change("seed", Number(e.target.value))}
              />
              <FieldDescription>
                Одинаковые настройки и seed воспроизводят набор. Один seed с
                разными настройками не означает одинаковые события.
              </FieldDescription>
            </Field>
          </FieldGroup>
        </details>
        <div className="lab-action-row">
          <Button
            disabled={disabled}
            onClick={() =>
              void act(
                () =>
                  command.submit("/api/lab/generation/probe/", {
                    config: { ...prepared(), n: Math.min(config.n, 500) },
                  }),
                "Проба сохранена. Откройте её в сравнении запусков."
              )
            }
          >
            Проверить пробу
          </Button>
          <Button
            variant="outline"
            disabled={disabled}
            onClick={() =>
              void act(
                () =>
                  command.submit("/api/lab/generation/runs/", {
                    config: prepared(),
                  }),
                "Полный набор поставлен в очередь. Его состояние видно в списке запусков."
              )
            }
          >
            Создать полный набор
          </Button>
        </div>
        <details>
          <summary>Сохранённые настройки</summary>
          <FieldGroup className="live-lab-form-grid">
            <Field>
              <FieldLabel htmlFor="generation-copy-run">
                Загрузить настройки завершённой генерации
              </FieldLabel>
              <NativeSelect
                id="generation-copy-run"
                defaultValue=""
                disabled={disabled}
                onChange={(event) => {
                  const source = generatedRuns.find(
                    (run) => run.id === event.target.value
                  )
                  if (!source) return
                  const next = copyGenerationConfig(
                    source.config as Record<string, unknown>,
                    config
                  )
                  adopt(next)
                  setName(`Копия ${source.id.slice(0, 8)}`)
                  setNotice(
                    `Настройки запуска ${source.id.slice(0, 8)} загружены в форму. Исходный запуск сохранён.`
                  )
                }}
              >
                <NativeSelectOption value="">
                  Выберите запуск
                </NativeSelectOption>
                {generatedRuns.map((run) => (
                  <NativeSelectOption key={run.id} value={run.id}>
                    {run.id.slice(0, 8)} · seed {run.config.seed} ·{" "}
                    {run.config.fraud_scenario}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
              <FieldDescription>
                Настройки копируются в форму; новый запуск создаётся только
                отдельной кнопкой. Старые смеси без заданной доли ATO сохраняют
                прежний режим.
              </FieldDescription>
            </Field>
          </FieldGroup>
          <FieldGroup className="live-lab-form-grid">
            <Field>
              <FieldLabel htmlFor="generation-preset">Мой вариант</FieldLabel>
              <NativeSelect
                id="generation-preset"
                defaultValue=""
                disabled={disabled}
                onChange={(e) => {
                  const found = presets.saved.find(
                    (row) => row.id === e.target.value
                  )
                  if (found) {
                    adopt(copyGenerationConfig(found.config, initial))
                  }
                }}
              >
                <NativeSelectOption value="">
                  Выберите вариант
                </NativeSelectOption>
                {presets.saved.map((row) => (
                  <NativeSelectOption key={row.id} value={row.id}>
                    {row.name}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
            </Field>
            <Field>
              <FieldLabel htmlFor="generation-name">
                Название настроек
              </FieldLabel>
              <Input
                id="generation-name"
                maxLength={100}
                value={name}
                disabled={disabled}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
          </FieldGroup>
          <Button
            variant="outline"
            disabled={disabled || !name.trim()}
            onClick={() =>
              void act(async () => {
                await api("/api/lab/generation/presets/", {
                  name,
                  config: prepared(),
                })
                setPresets(await api<Presets>("/api/lab/generation/presets/"))
              }, "Настройки сохранены.")
            }
          >
            Сохранить настройки
          </Button>
        </details>
        <details>
          <summary>Серия по одному параметру</summary>
          <p className="lab-caption">
            Заранее выберите 2-4 значения и 1-3 seed. Все результаты
            сохраняются; суммарно до 30 000 попыток. Изменяем мир, правила
            остаются прежними.
          </p>
          <FieldGroup className="live-lab-form-grid">
            <Field>
              <FieldLabel htmlFor="series-parameter">Что менять</FieldLabel>
              <NativeSelect
                id="series-parameter"
                value={parameter}
                disabled={disabled}
                onChange={(e) => {
                  setParameter(e.target.value)
                  setValues(
                    e.target.value === "fraud_ratio"
                      ? "0.01, 0.05"
                      : e.target.value === "clients"
                        ? "20, 40"
                        : "10, 30"
                  )
                }}
              >
                <NativeSelectOption value="fraud_ratio">
                  Доля мошеннических попыток
                </NativeSelectOption>
                <NativeSelectOption value="clients">
                  Число участников
                </NativeSelectOption>
                <NativeSelectOption value="duration_days">
                  Продолжительность
                </NativeSelectOption>
              </NativeSelect>
            </Field>
            <Field>
              <FieldLabel htmlFor="series-values">
                Значения через запятую
              </FieldLabel>
              <Input
                id="series-values"
                value={values}
                disabled={disabled}
                onChange={(e) => setValues(e.target.value)}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="series-seeds">Seed через запятую</FieldLabel>
              <Input
                id="series-seeds"
                value={seeds}
                disabled={disabled}
                onChange={(e) => setSeeds(e.target.value)}
              />
            </Field>
          </FieldGroup>
          <Button
            variant="outline"
            disabled={disabled}
            onClick={() =>
              void act(
                () =>
                  command.submit("/api/lab/generation/series/", {
                    config: prepared(),
                    parameter,
                    values: values
                      .split(",")
                      .map((value) =>
                        parameter === "fraud_ratio"
                          ? value.trim()
                          : Number(value.trim())
                      ),
                    seeds: seeds
                      .split(",")
                      .map((value) => Number(value.trim())),
                  }),
                "План серии сохранён, запуски поставлены в очередь."
              )
            }
          >
            Запустить указанную серию
          </Button>
        </details>
      </CardContent>
    </Card>
  )
}
