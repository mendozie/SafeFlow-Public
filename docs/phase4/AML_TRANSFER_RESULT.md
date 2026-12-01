# AML-TR01: результат frozen HI-to-LI transfer

[Протокол](AML_TRANSFER_PROTOCOL.md) · [Таблицы](AML_TRANSFER_RESULT.json)

Пять exact сохранённых HGB artifacts применены к отдельной LI history с прежними HI validation thresholds. Новых fits, encoder fitting и threshold selection нет. Aggregate LI labels были открыты при source qualification; это synthetic same-generator transfer, не скрытый final и не независимое подтверждение банковского fraud-качества. HI/LI accounts не соединялись; возможное пересечение аккаунтов не исследовалось.

Primary all-format history содержит 6923826 rows. Check ACH/Wire за 08-09-2022 - 10-09-2022 содержит 299690 rows / 793 positives. Все positives - ACH; Wire содержит 64574 negatives и ноль positives. Правильный статус Wire recall/AP - unsupported, а не успех детектора.

| LI check, frozen `fpr_001` | AP | TP / FP | Recall | FPR, ACH/Wire combined | Precision |
| --- | ---: | ---: | ---: | ---: | ---: |
| Payment | 0,01362 | 7 / 566 | 0,88% | 0,1894% | 1,22% |
| Sender16 | 0,28525 | 192 / 176 | 24,21% | 0,0589% | 52,17% |
| Bank-local receiver | 0,29106 | 195 / 206 | 24,59% | 0,0689% | 48,63% |
| Ideal global receiver | 0,31688 | 227 / 267 | 28,63% | 0,0893% | 45,95% |
| Sender-minus4 | 0,17116 | 164 / 455 | 20,68% | 0,1522% | 26,49% |

Первичная receiver utility не подтверждена: bank-local добавил 3 TP, pooled delta +0,38 п.п.; daily deltas -0,34 / +1,96 / -0,41 п.п. Бюджет 0,1% нарушен 10-09-2022 у sender (0,1223%) и bank-local (0,1410%). Все пять candidates нарушают этот бюджет хотя бы в одном дне. Ideal global также не подтверждает допустимую bank-local utility: pooled прибавка к bank-local 4,04 п.п., daily burden FAIL, полнота такого наблюдения для native банка не доказана.

Primary `bank_local/strict` gate провален: pooled recall 28,75%, precision 21,84%, FPR 0,2730%; 10-09-2022 FPR 0,5909% превышает строгий предел 0,5%. Ни один из пяти candidates не проходит общий strict gate. У payment strict threshold остаётся `null` / `NO_ADMISSIBLE_VALIDATION_POINT`; отсутствие alerts не объявляется качеством.

Currency-block dependence criterion тоже не пройден: original sender minus minus4 recall =3,53 п.п. при нарушенных daily budgets, меньше заранее заданных 5 п.п. Снижение AP после удаления блока поддерживает его полезность для ranking этой recipe; оно не доказывает shortcut или same-burden loss. Original sender threshold и artifact сохранены.

Wire не получил ни одной false flag. Поэтому combined FPR занижает ACH-specific burden: sender ACH pooled FPR 0,0751%, а 10-09-2022 - 59/38614 =0,1528%. Форматные denominators и все daily counts сохранены в machine RESULT. Corpus negatives не приравниваются к установленной законности реальных переводов.

Выполнены load/transform/predict по 5 attempted и 5 completed; fit/preprocessor-fit =0. Runner wall 343,51 s, собственные predictions суммарно 6,72 s. Это время запуска, не всей разработки. После materialization и в final source/producer/runtime/registration checks PASS. Raw score arrays, row mapping, feature cache, provenance и семь output pins сохранены. До первого model call authenticated saved-state readback подтвердил exact bytes 14 опубликованных source/registration files. Новая deserialization получает только hash-verified raw buffer.

Независимый saved-score audit воспроизвёл все pooled/daily/format AP, counts, ratios и gates до `1e-13`, подтвердил frozen descriptors/thresholds, 11 input/model pins, 7 output pins, 13 current/snapshot producer pins и raw source/runtime/snapshot manifest hashes. Полная projection и runtime-file census повторно не выполнялись; модель не десериализовалась, новых learner calls нет. Отдельный process reload не добавлялся, поскольку exact raw artifacts ранее проверены на HI; сохранённый reload receipt не заменяет повторное исполнение.

Posthoc error diagnosis: из 793 positives 639 имеют прежнюю same-currency sender history (82 TP / 557 FN), 154 не имеют её (110 TP / 44 FN). Поэтому 557 из 601 пропуска sender не являются currency cold-start. Minus4 получает 24 дополнительных TP в первой группе, но теряет 52 во второй, итог -28. Это ассоциация при разных frozen thresholds и нагрузке, не доказательство shortcut; incoming design после этих LI результатов не менялся.

Результат подтверждает ограниченную переносимость найденной HI recipe: sender recall на двух корпусах 46,42% и 24,21% при одном frozen threshold. Это различие корпусов, а не оценка падения качества на одной популяции; оно не доказывает невозможность всех других моделей. Повторять receiver-prefix fit ради небольшой прибавки сейчас не обосновано.
