import type { ComponentProps } from "react"
import { Button } from "@/components/ui/button"
import anna from "../src/workspace/assets/avatar-anna.webp"
import ivan from "../src/workspace/assets/avatar-ivan.webp"
import elena from "../src/workspace/assets/avatar-elena.webp"

export function LinkButton({
  href,
  children,
  variant,
  className,
}: {
  href: string
  children: React.ReactNode
  variant?: ComponentProps<typeof Button>["variant"]
  className?: string
}) {
  return (
    <Button
      render={<a href={href} />}
      nativeButton={false}
      variant={variant}
      className={className}
    >
      {children}
    </Button>
  )
}

const portraits: Record<string, string> = {
  "Анна Морозова": anna,
  "Иван Кузнецов": ivan,
  "Елена Соколова": elena,
}
export function Avatar({ name }: { name: string }) {
  const src = portraits[name]
  return src ? (
    <img className="recipient-avatar" src={src} width="46" height="46" alt="" />
  ) : (
    <span className="recipient-avatar" aria-hidden="true">
      {name
        .split(" ")
        .map((part) => part[0])
        .slice(0, 2)
        .join("")}
    </span>
  )
}
