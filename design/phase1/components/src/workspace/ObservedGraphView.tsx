import { useId } from "react"
import type { ObservedGraph } from "../api/lab-analysis"

export default function ObservedGraphView({
  edges,
  onAccount,
}: {
  edges: ObservedGraph["edges"]
  onAccount: (id: string) => void
}) {
  const marker = useId().replaceAll(":", "")
  const all = [...new Set(edges.flatMap((edge) => [edge.source, edge.target]))]
  const nodes = all
    .slice(0, 12)
    .map((id, index, list) => ({
      id,
      x:
        180 + 128 * Math.cos((index * 2 * Math.PI) / list.length - Math.PI / 2),
      y:
        180 + 128 * Math.sin((index * 2 * Math.PI) / list.length - Math.PI / 2),
    }))
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const shown = edges.filter(
    (edge) => byId.has(edge.source) && byId.has(edge.target)
  )
  if (!nodes.length) return <p>В этом срезе нет связей для схемы.</p>
  return (
    <figure className="lab-observed-graph">
      <svg
        viewBox="0 0 360 360"
        aria-label="Направления наблюдаемых переводов между счетами"
      >
        <defs>
          <marker
            id={marker}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" />
          </marker>
        </defs>
        {shown.map((edge) => {
          const source = byId.get(edge.source)!
          const target = byId.get(edge.target)!
          const dx = target.x - source.x
          const dy = target.y - source.y
          const distance = Math.hypot(dx, dy) || 1
          return (
            <line
              key={`${edge.source}:${edge.target}`}
              x1={source.x + (dx / distance) * 17}
              y1={source.y + (dy / distance) * 17}
              x2={target.x - (dx / distance) * 20}
              y2={target.y - (dy / distance) * 20}
              stroke="currentColor"
              strokeOpacity="0.45"
              markerEnd={`url(#${marker})`}
            >
              <title>
                {edge.source} → {edge.target}: {edge.count} переводов
              </title>
            </line>
          )
        })}
        {nodes.map((node) => (
          <g
            key={node.id}
            role="button"
            tabIndex={0}
            aria-label={`Показать связи счёта ${node.id}`}
            onClick={() => onAccount(node.id)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault()
                onAccount(node.id)
              }
            }}
            className="lab-observed-node"
          >
            <title>{node.id}</title>
            <circle
              cx={node.x}
              cy={node.y}
              r="16"
              fill="var(--background)"
              stroke="currentColor"
              strokeWidth="2"
            />
            <text
              x={node.x}
              y={node.y + 32}
              textAnchor="middle"
              fontSize="12"
              fill="currentColor"
            >
              {node.id.slice(0, 8)}
            </text>
          </g>
        ))}
      </svg>
      <figcaption>
        Стрелка показывает направление перевода. На схеме {nodes.length} из{" "}
        {all.length} счетов и {shown.length} из {edges.length} связей текущего
        среза. Выберите счёт для фильтра; суммы и события перечислены ниже.
      </figcaption>
    </figure>
  )
}
