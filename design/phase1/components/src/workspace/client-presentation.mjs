export function contactName(name) {
  const [first = "", surname] = name.trim().split(/\s+/u)
  return surname ? `${first} ${Array.from(surname)[0]}.` : first
}

const currency = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
})
export function operationAmount(minor, direction = "outgoing") {
  return `${direction === "incoming" ? "+" : "−"}${currency.format(minor / 100)}`
}
