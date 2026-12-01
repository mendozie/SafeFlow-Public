import { focusLabSection } from "./lab-section-focus"

export default function LabSectionNavigation({
  privateCompute,
}: {
  privateCompute: boolean
}) {
  const sections = [
    ["lab-analysis-comparison", "Выбрать запуски для сравнения"],
    ["lab-analysis-sandbox", "Правила и пороги"],
    ["lab-runs", "Все запуски"],
    ...(privateCompute ? [["generation-controls", "Настройки генерации"]] : []),
  ]
  return (
    <div className="live-lab-start">
      <ol className="live-lab-steps" aria-label="Порядок проверки">
        <li>
          <span>1</span>
          <strong>Выберите А и Б</strong>
        </li>
        <li>
          <span>2</span>
          <strong>Сравните и разберите ошибки</strong>
        </li>
        <li>
          <span>3</span>
          <strong>Проверьте правила в песочнице</strong>
        </li>
      </ol>
      <nav className="live-lab-nav" aria-label="Разделы лаборатории">
        {sections.map(([id, label]) => (
          <button
            key={id}
            type="button"
            data-primary={id === "lab-analysis-comparison"}
            aria-controls={id}
            onClick={() => focusLabSection(id)}
          >
            {label}
          </button>
        ))}
      </nav>
    </div>
  )
}
