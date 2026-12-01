import { useSyncExternalStore } from "react"
import { motionMode, setMotionMode, subscribeMotion } from "./motion-preference"
export default function MotionSettings() {
  const mode = useSyncExternalStore(subscribeMotion, motionMode)
  return <label className="motion-setting"><span>Движение</span><select aria-label="Анимации интерфейса" value={mode} onChange={event=>setMotionMode(event.target.value)}><option value="full">Полное</option><option value="system">Как в системе</option><option value="minimal">Минимальное</option></select></label>
}
