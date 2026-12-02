import { PDFDocument, rgb, type PDFFont } from "pdf-lib"
import fontkit from "@pdf-lib/fontkit"
import type { Operation } from "./client-session.mjs"
import { receiptData } from "./receipt-data.ts"

type ReceiptAssets = { font: Uint8Array; handwriting: Uint8Array }
async function fetchBytes(url: URL) {
  const response = await fetch(url)
  if (!response.ok) throw new Error("Не удалось загрузить оформление квитанции")
  return new Uint8Array(await response.arrayBuffer())
}
async function loadAssets(): Promise<ReceiptAssets> {
  const [font, handwriting] = await Promise.all([
    fetchBytes(
      new URL("../../../workspace/assets/Inter-variable.ttf", import.meta.url)
    ),
    fetchBytes(
      new URL(
        import.meta.env.BASE_URL + "assets/receipt-handwritten.png",
        window.location.href
      )
    ),
  ])
  return { font, handwriting }
}

function lines(text: string, font: PDFFont, size: number, width: number) {
  const output: string[] = []
  let current = ""
  for (const word of text.replace(/\s+/gu, " ").trim().split(" ")) {
    if (current && font.widthOfTextAtSize(`${current} ${word}`, size) > width) {
      output.push(current)
      current = ""
    }
    for (const character of `${current ? " " : ""}${word}`) {
      if (font.widthOfTextAtSize(current + character, size) > width) {
        output.push(current)
        current = ""
      }
      current += character
    }
  }
  if (current) output.push(current)
  return output
}

/** Text and money come from the operation; the optional assets seam supports offline PDF QA. */
export async function generateReceiptPdf(
  operation: Operation,
  assets?: ReceiptAssets,
  live = false
): Promise<Uint8Array> {
  const data = receiptData(operation, live)
  const resources = assets ?? (await loadAssets())
  const document = await PDFDocument.create()
  document.registerFontkit(fontkit)
  // fontkit 1.1.1 subsetting this variable Inter drops visible glyphs in Poppler.
  // Full embedding preserves Cyrillic and digits; the PDF probe renders the result.
  const font = await document.embedFont(resources.font)
  const handwriting = await document.embedPng(resources.handwriting)
  const rows = [
    [
      "Операция",
      data.direction === "incoming" ? "Входящий перевод" : "Исходящий перевод",
    ],
    ["Статус", "Исполнен"],
    ["Дата и время", data.date],
    [
      data.direction === "incoming" ? "Отправитель" : "Получатель",
      data.contact,
    ],
    [
      data.direction === "incoming" ? "Счёт отправителя" : "Счёт получателя",
      data.account,
    ],
    ["Комиссия", data.fee],
    ...(data.note ? [["Сообщение", data.note]] : []),
  ].map(([label, value]) => ({ label, value: lines(value, font, 12, 205) }))
  const rowHeight = rows.reduce(
    (sum, row) => sum + Math.max(32, row.value.length * 17 + 15),
    0
  )
  const numberLines = lines(data.number, font, 10, 354)
  const height = Math.max(720, 415 + rowHeight + numberLines.length * 14)
  const page = document.addPage([450, height])
  const ink = rgb(0.07, 0.2, 0.17)
  const muted = rgb(0.4, 0.46, 0.43)
  const white = rgb(1, 1, 1)
  page.drawRectangle({
    x: 0,
    y: 0,
    width: 450,
    height,
    color: rgb(0.94, 0.96, 0.94),
  })
  page.drawRectangle({
    x: 20,
    y: 18,
    width: 410,
    height: height - 36,
    color: white,
  })
  for (let x = 20; x < 430; x += 14) {
    page.drawSvgPath("M 0 0 L 7 7 L 14 0 Z", { x, y: 18, color: white })
    page.drawSvgPath("M 0 0 L 7 -7 L 14 0 Z", {
      x,
      y: height - 18,
      color: white,
    })
  }
  function text(value: string, x: number, top: number, size = 12, color = ink) {
    page.drawText(value, { x, y: height - top, size, font, color })
  }
  text("SafeFlow", 48, 64, 24)
  text(
    live ? "КВИТАНЦИЯ СИНТЕТИЧЕСКОГО БАНКА" : "ДЕМОНСТРАЦИОННАЯ КВИТАНЦИЯ",
    48,
    91,
    9,
    muted
  )
  text(
    data.amount,
    48,
    142,
    Math.min(30, 354 / font.widthOfTextAtSize(data.amount, 1))
  )
  text("Перевод исполнен", 48, 167, 12)
  page.drawLine({
    start: { x: 48, y: height - 189 },
    end: { x: 402, y: height - 189 },
    thickness: 0.6,
    color: rgb(0.83, 0.88, 0.84),
  })
  let top = 218
  for (const row of rows) {
    text(row.label, 48, top, 11, muted)
    row.value.forEach((line, index) => text(line, 197, top + index * 17))
    top += Math.max(32, row.value.length * 17 + 15)
  }
  top += 14
  page.drawCircle({
    x: 91,
    y: height - top - 25,
    size: 37,
    borderWidth: 1,
    borderColor: rgb(0.27, 0.5, 0.43),
    opacity: 0.8,
  })
  text("SafeFlow", 65, top + 17, 10)
  text("DEMO", 72, top + 34, 12)
  text("СИНТЕТИКА", 63, top + 48, 8)
  page.drawImage(handwriting, {
    x: 151,
    y: height - top - 68,
    width: 240,
    height: 100,
  })
  top += 109
  text("Квитанция №", 48, top, 10, muted)
  numberLines.forEach((line, index) =>
    text(line, 48, top + 20 + index * 14, 10)
  )
  top += 53 + numberLines.length * 14
  text(
    "Учебная операция. Не подтверждает перевод реальных денег.",
    48,
    top,
    9,
    muted
  )
  document.setTitle(`SafeFlow: ${data.number}`)
  document.setSubject(
    live
      ? "Сохранённая операция синтетического банка"
      : "Демонстрационная квитанция синтетической операции"
  )
  document.setLanguage("ru-RU")
  return document.save()
}
