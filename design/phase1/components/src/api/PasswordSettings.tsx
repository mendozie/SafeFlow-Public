import { useRef, useState, type FormEvent } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Field, FieldLabel, FieldGroup } from "@/components/ui/field"
import { Dialog, DialogTrigger, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { api, errorMessage } from "./http"

export default function PasswordSettings({ username }: { username: string }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const [current, setCurrent] = useState("")
  const [password, setPassword] = useState("")
  const [confirmation, setConfirmation] = useState("")
  const [error, setError] = useState("")
  const [saved, setSaved] = useState(false)
  const clear = () => { setCurrent(""); setPassword(""); setConfirmation(""); setError(""); setSaved(false) }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (lock.current) return
    setError(""); setSaved(false)
    if (password !== confirmation) { setError("Новые пароли не совпадают."); return }
    lock.current = true; setBusy(true)
    try {
      await api("/api/password/", { current_password: current, new_password: password, confirm_password: confirmation })
      setCurrent(""); setPassword(""); setConfirmation(""); setSaved(true)
    } catch (cause) { setError(errorMessage(cause)) }
    finally { lock.current = false; setBusy(false) }
  }
  return <Dialog open={open} onOpenChange={(value) => { if (!busy) { clear(); setOpen(value) } }}>
    <DialogTrigger render={<Button variant="outline" />}>Пароль</DialogTrigger>
    <DialogContent>
      <DialogHeader><DialogTitle>Изменить пароль</DialogTitle><DialogDescription>Не менее 10 символов. Не используйте распространённый пароль или только цифры. После смены другие сеансы завершатся; этот останется открыт.</DialogDescription></DialogHeader>
      <form onSubmit={submit}>
        <input type="hidden" autoComplete="username" value={username} readOnly />
        <FieldGroup>
          <Field><FieldLabel htmlFor="password-current">Текущий пароль</FieldLabel><Input id="password-current" type="password" autoComplete="current-password" required maxLength={128} value={current} disabled={busy} onChange={(e) => { setCurrent(e.target.value); setSaved(false) }} /></Field>
          <Field><FieldLabel htmlFor="password-new">Новый пароль</FieldLabel><Input id="password-new" type="password" autoComplete="new-password" required minLength={10} maxLength={128} value={password} disabled={busy} onChange={(e) => { setPassword(e.target.value); setSaved(false) }} /></Field>
          <Field><FieldLabel htmlFor="password-confirm">Повторите новый пароль</FieldLabel><Input id="password-confirm" type="password" autoComplete="new-password" required maxLength={128} value={confirmation} disabled={busy} onChange={(e) => { setConfirmation(e.target.value); setSaved(false) }} /></Field>
          {error && <p role="alert">{error}</p>}
          <p role="status" aria-live="polite">{saved ? "Пароль изменён. Другие сеансы завершены." : busy ? "Сохраняем новый пароль…" : ""}</p>
          <Button type="submit" disabled={busy}>{busy ? "Сохранение…" : "Сохранить пароль"}</Button>
        </FieldGroup>
      </form>
    </DialogContent>
  </Dialog>
}
