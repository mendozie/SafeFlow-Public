# B179 B0: контракт native-входов

Контракт версии B0. Буквальные примеры ниже задают ожидаемые значения при указанных входах.

Предмет переноса - один B179 B0: 417628 bytes, SHA-256 164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f, threshold 0.8049762032926083. Новые fit, изменение модели/порога, LC01 как дополнительные признаки и источник СБП в этот контракт не входят. Исторические 0/18 обязательных групп сохраняются; корректная интеграция сама по себе не повышает fraud quality.

## 1. Каноническая функция и общие единицы

Единственный расчёт 179 координат - [event_prefix_v2.project_prefix](../../scripts/phase4/event_prefix_v2.py), включая импортируемый [event_policy_projector.project](../../scripts/phase4/event_policy_projector.py). Native adapter собирает наблюдения, фиксирует snapshot и проверяет scope; формулы не переписывает. Descriptor связывает порядок PREFIX_FEATURE_NAMES, модель, runtime, encoder, импортируемый projector и native producers через source hashes.

Все индексы далее начинаются с нуля. Вектор имеет shape (179,) и dtype float64. Суммы исходных событий - целые копейки RUB; деление и log1p выполняет canonical projector. log1p(x) = ln(1+x), натуральный логарифм. Возраст и gap payment/inflow tokens измеряются в секундах; minutes_since_* - в минутах. Timestamp должен быть timezone-aware; _at приводит его к UTC+03:00. Порядок - по (event time, sequence), а не только по PK.

World.sequence из ObservedEvent и FinancialEvent.pk - разные шкалы. B179 candidate.sequence соответствует PK financial attempt; history.sequence соответствует PK FinancialEvent. Opaque IDs служат только scope, equality и join; не становятся численными или категориальными tokens модели.

JSON snapshot сохраняет пропуски как null. На численной границе null восстанавливается в NaN; NaN mask и порядок должны совпасть с canonical encoder. Нули, false, неизвестное значение и padding не взаимозаменяемы. JSONB не должен получать NaN/Infinity как JSON numbers.

Native config сохраняет NumPy 2.5.3 и XGBoost 3.4.1. Runtime проверяется при чтении descriptor и перед каждым native model_score, в том числе после повторного запуска сервера с уже сохранённым World. Прежняя успешная проверка descriptor не разрешает scoring в другом runtime.

## 2. Native источники и snapshot

Источник history - FinancialEvent выбранных world и owner; поля envelope: event_id, owner_id, account_id, instruction_id, at, sequence, kind, amount_minor, payload. World проверяется до превращения ORM rows в envelope: canonical encoder сам не устанавливает world scope. Исходный payload сохраняется без переклассификации.

Analyst cash refund отражается [record_cash_refund](../../bank/financial_events.py) в той же atomic операции, что ledger и balances: на стороне списания создаются kind=refund и cash_outflow, на стороне зачисления - cash_inflow с inflow_type=other. У всех трёх rows instruction_id равен refund Payment.pk. Refund не создаёт attempt или settle, не добавляет payment token и не делает recipient знакомым через settle. Его фактическое cash movement участвует в соответствующих агрегатах и inflow tokens; вид refund остаётся доступен в history. [analyst.create_refund](../../bank/analyst.py) входит в native producer source pins.

| Вход | Native источник и ограничение |
|---|---|
| owner_id, world_id | Locked банковский owner/world текущего распоряжения; совпадают для candidate, history и collections |
| account_id cash | Account.pk исходного cash счёта, строковое представление |
| account_id credit | CreditFacility.pk, а не CreditFacility.account_id: последний обозначает связанный cash Account |
| instruction_id | Payment.pk либо CreditInstruction.pk, строковое представление; вместе с account_id образует lifecycle join key |
| amount_minor | Сумма распоряжения или отдельного journal event; не сумма вместе с неизвестной комиссией |
| available_minor | Locked cash balance-reserved либо credit_engine.view(state).available_minor до текущего reserve; значение фиксируется при решении |
| operation_kind | Наблюдаемый вид операции; текущий cash P2P - transfer. Нужен также для исключения auxiliary credit funding |
| recipient_id | Account.pk получателя либо уже поддерживаемый public merchant identifier; не имя сценария и не private роль |
| recipient_new | Для own recipient - false; иначе отсутствие прошлого owner-wide settle к recipient в том же causal prefix. Не подменяется legacy source-target Payment.exists() |
| device_changed | Исходное допустимое nullable observation. Обычный manual HTTP перевод без такого наблюдения сохраняет null; UA/LC01 не превращаются в device_changed |
| owned_recipient_ids | Полная frozen collection Account.pk данного owner/world; не только текущий target, primary account или активные UI recipients |
| credit_account_ids | Полная frozen collection CreditFacility.pk данного owner/world, включая facilities с историей; не только активные facilities и не их связанные Account.pk |

Первоначальная оценка материализует actual-visible prefix один раз под существующей транзакционной границей World -> owner -> accounts. Префикс можно захватить до создания текущего financial attempt, затем прикрепить candidate с его PK; до оценки нет текущих reserve/settle effects. Idempotent retry возвращает сохранённое решение.

Минимальное содержимое воспроизводимого snapshot:

    schema/version, world_id, owner_id
    candidate: financial sequence, at, account/instruction/recipient IDs,
               operation_kind, amount_minor, available_minor,
               recipient_new, device_changed
    history: actual-visible envelopes, либо их exact IDs и проверяемый hash
    owned_recipient_ids, credit_account_ids
    coverage/admission, snapshot hash, encoder/producer hashes

Novelty вычисляется из этой же materialization, не отдельным query сегодняшнего состояния. При воспроизведении не читаются сегодняшние balances, Payment.state, CreditInstruction.state, account membership или поздние rows по одному cutoff. Если сохранены только IDs, исходные append-only envelopes восстанавливаются по этим IDs и проверяются hash; collections и available берутся из snapshot.

SQL cutoff для ordinary writer path одновременно ограничивает event time и financial PK. При этом PK не является временем commit: отдельный writer может выделить меньший PK, но commit после snapshot. Его отсутствие в actual-visible materialization сохраняется. World lock сериализует соблюдающие его producers; произвольный direct writer или историческое изменение ownership не получают обещания глобальной serializability.

Для передачи истории encoder нужен полный causal owner prefix. SQL-ограничение до 30 дней потеряет outstanding reserve старше 30 дней. Ограничение восемью attempts потеряет девятый attempt, необходимый для gap самого старого сохранённого token. Window и slicing выполняет canonical функция.

## 3. Координаты 0-26: агрегаты

В таблице H24 и H30 - события выбранного owner/world до candidate key, с event time не ранее candidate.at-24h и candidate.at-30d соответственно; обе нижние границы включены. Reserve state вычисляется по всему causal prefix до применения H30. Суммы/количества относятся к локальному журналу, а не к неизвестной полной истории клиента во всех банках.

| Index | Exact name | Источник / формула | Missing и границы |
|---:|---|---|---|
| 0 | amount_minor | Candidate amount | Native Payment amount; без подстановки из truth |
| 1 | recipient_new | Candidate nullable bool -> 0/1 | null -> NaN |
| 2 | recipient_new_missing | 1 при recipient_new=null | Иначе 0 |
| 3 | device_changed | Candidate nullable bool -> 0/1 | null -> NaN |
| 4 | device_changed_missing | 1 при device_changed=null | Иначе 0 |
| 5 | available_minor | Candidate pre-reserve capacity | null -> NaN; известный 0 остаётся 0 |
| 6 | available_missing | 1 при available_minor=null | При известном 0 равно 0 |
| 7 | amount_to_available | Candidate amount / available | Нет capacity или capacity=0 -> NaN |
| 8 | attempt_count_24h | Число kind=attempt в H24 | Текущий attempt исключён |
| 9 | attempt_amount_24h | Сумма amount kind=attempt в H24 | Не только settled attempts |
| 10 | settled_count_24h | Число kind=settle в H24 | Не mutable Payment.state |
| 11 | settled_amount_24h | Сумма amount kind=settle в H24 | Без повторного сложения cash_outflow |
| 12 | decline_count_24h | Число kind=decline в H24 | Отдельный observed outcome |
| 13 | outstanding_reserved_minor | Сумма незакрытых reserve по (account_id,instruction_id) | Сохраняет reserve старше H30; release/settle закрывают соответствующий key |
| 14 | cash_outflow_24h | Сумма kind=cash_outflow в H24 | Не все settlements |
| 15 | settled_median_30d | Median amount kind=settle в H30 | Пусто -> NaN |
| 16 | amount_to_settled_median | Candidate amount / median | Пустой/нулевой median -> NaN |
| 17 | cash_inflow_24h | Сумма kind=cash_inflow в H24 | Credit limit release сюда не входит |
| 18 | history_count_30d | Количество всех rows H30 | Включает opening/outcomes; не число независимых переводов |
| 19 | bank_credit_inflow_24h | Cash inflows с inflow_type=bank_credit в H24 | Только записанный тип |
| 20 | own_topup_inflow_24h | Cash inflows с inflow_type=own_topup в H24 | Локальный own transfer не называется СБП |
| 21 | salary_inflow_24h | Cash inflows с inflow_type=salary в H24 | Не выводить из note, суммы или имени отправителя |
| 22 | unknown_inflow_24h | Cash inflows с payload.get(inflow_type, unknown)=unknown в H24 | Отсутствующий ключ учитывается; explicit other/None не нормализуются |
| 23 | credit_released_24h | Сумма kind=credit_limit_released в H24 | Рост доступного лимита не становится cash income |
| 24 | minutes_since_cash_inflow | Возраст последнего cash_inflow в H30 / 60 | Нет события -> NaN |
| 25 | minutes_since_credit_release | Возраст последнего credit_limit_released в H30 / 60 | Нет события -> NaN |
| 26 | spend_to_inflow_24h | (settled_amount_24h + candidate amount) / cash_inflow_24h | Inflow=0 -> NaN |

Внутренний ordinary cash settlement создаёт settle, cash_outflow и cash_inflow; последнее получает own_topup для same-owner transfer и other для другого владельца. Credit producer отдельно пишет доступность лимита и фактические cash ledger changes. При отсутствии salary events соответствующий локальный агрегат равен нулю; это не утверждение об отсутствии зарплаты у человека. Native record() не принимает explicit inflow_type=null, хотя canonical prefix имеет missing semantics для None; такой row не следует создавать через обход валидации.

## 4. Координаты 27-146: восемь payment tokens

Полное имя каждой координаты - payment_s_suffix, где s=0..7. Ниже указаны все suffix в точном порядке; index = offset(s) + local index. Slot 0 содержит новейший допустимый attempt, slot 7 - восьмой.

| Slot s | Offset | Полный диапазон | Имена первой и последней координат |
|---:|---:|---|---|
| 0 | 27 | 27-41 | payment_0_present ... payment_0_pending |
| 1 | 42 | 42-56 | payment_1_present ... payment_1_pending |
| 2 | 57 | 57-71 | payment_2_present ... payment_2_pending |
| 3 | 72 | 72-86 | payment_3_present ... payment_3_pending |
| 4 | 87 | 87-101 | payment_4_present ... payment_4_pending |
| 5 | 102 | 102-116 | payment_5_present ... payment_5_pending |
| 6 | 117 | 117-131 | payment_6_present ... payment_6_pending |
| 7 | 132 | 132-146 | payment_7_present ... payment_7_pending |

| Local index | Exact suffix | Источник / значение при present=1 | Padding |
|---:|---|---|---|
| 0 | present | 1 для прошлого attempt в H30 | 0 |
| 1 | log_amount | ln(1 + attempt.amount_minor) | NaN |
| 2 | log_age_seconds | ln(1 + candidate.at-attempt.at в секундах) | NaN |
| 3 | log_previous_gap_seconds | ln(1 + gap до предыдущего допустимого attempt) | NaN |
| 4 | gap_missing | 1, если предыдущего attempt нет | 1 |
| 5 | credit_account | 1 при account_id в frozen credit_account_ids, иначе 0 | NaN |
| 6 | account_missing | 1 при отсутствующем account_id; тогда credit_account=NaN | 1 |
| 7 | same_recipient | Равенство attempt recipient текущему candidate recipient | NaN |
| 8 | recipient_missing | 1 при отсутствии любого из сравниваемых recipient IDs; тогда same_recipient=NaN | 1 |
| 9 | device_changed | Nullable bool исходного attempt payload -> 0/1; null -> NaN | NaN |
| 10 | device_missing | 1 при device_changed=null | 1 |
| 11 | settled | 1 для наблюдённого linked terminal settle | 0 |
| 12 | declined | 1 для наблюдённого linked terminal decline | 0 |
| 13 | released | 1 для наблюдённого linked release без последующего decline | 0 |
| 14 | pending | 1 для attempt без terminal outcome; reserve также pending | 0 |

Auxiliary funding исключается только при одновременном account_id в credit_account_ids, operation_kind=transfer и recipient_id в owned_recipient_ids. Cash self-transfer и credit purchase не исключаются. Это исключение действует на payment tokens и их gap, а не на 27 агрегатов.

Lifecycle использует (account_id,instruction_id) и только outcomes до candidate key. Допустимы pending->reserve, pending->settle, pending->decline, reserved->settle, reserved->release, released->decline; reserved отображается как pending. Missing join IDs оставляют token pending. Orphan outcome без attempt в H30 не создаёт token, но не удаляется из aggregate history. Повторный attempt с тем же linked key и невозможный переход отвергаются canonical encoder.

## 5. Координаты 147-178: четыре inflow tokens

Полное имя - inflow_s_suffix, s=0..3; index = offset(s) + local index. Slot 0 - последний cash_inflow в H30. Первоначальные amounts и timestamps не меняются.

| Slot s | Offset | Полный диапазон | Имена первой и последней координат |
|---:|---:|---|---|
| 0 | 147 | 147-154 | inflow_0_present ... inflow_0_source_missing |
| 1 | 155 | 155-162 | inflow_1_present ... inflow_1_source_missing |
| 2 | 163 | 163-170 | inflow_2_present ... inflow_2_source_missing |
| 3 | 171 | 171-178 | inflow_3_present ... inflow_3_source_missing |

| Local index | Exact suffix | Источник / значение при present=1 | Padding |
|---:|---|---|---|
| 0 | present | 1 для cash_inflow в H30 | 0 |
| 1 | log_amount | ln(1 + inflow.amount_minor) | NaN |
| 2 | log_age_seconds | ln(1 + возраст в секундах) | NaN |
| 3 | bank_credit | 1 при explicit bank_credit | 0 |
| 4 | salary | 1 при explicit salary | 0 |
| 5 | own_topup | 1 при explicit own_topup | 0 |
| 6 | unknown | 1 при explicit unknown или other | 0 |
| 7 | source_missing | 1 при отсутствии/None исходного типа; тогда все четыре type flags равны 0 | 1 |

Explicit other сохраняется в snapshot как other. В token он попадает в residual unknown bucket, но в A27 unknown_inflow_24h не входит. Отсутствующий ключ даёт source_missing=1 и token unknown=0, а aggregate unknown_inflow_24h включает его amount. Нормализация этих случаев изменит frozen contract.

## 6. Независимые буквальные примеры

Все суммы далее в копейках RUB. Все timestamps - MSK. Это ручные ожидания по приведённым rows, не вызовы projector и не результат банковского прогона. При переносе в tests expected values должны быть заданы буквально или через независимое ln, а не получены повторным вызовом project_prefix/project_snapshot.

### 6.1. Один исполненный перевод, other и отсутствующий source

Candidate: 22.10.2026 12:00:00, financial PK=8, cash account C, recipient R, amount=400, available=1400, recipient_new=false, device_changed=null. Один owner/world, owned_recipient_ids={C}; credit_account_ids={F}, где F - существующий facility ID. В history нет других rows.

| PK | Время | Kind | Amount | Account/instruction | Payload |
|---:|---|---|---:|---|---|
| 1 | 20.10.2026 12:00:00 | opening | 300 | C / null | Пусто |
| 2 | 21.10.2026 12:00:00 | cash_inflow | 1000 | C / null | inflow_type=other |
| 3 | 22.10.2026 11:55:00 | attempt | 100 | C / P | operation_kind=transfer, recipient_id=R, device_changed=null |
| 4 | 22.10.2026 11:55:00 | reserve | 100 | C / P | Пусто |
| 5 | 22.10.2026 11:56:00 | settle | 100 | C / P | recipient_id=R |
| 6 | 22.10.2026 11:56:00 | cash_outflow | 100 | C / P | Пусто |
| 7 | 22.10.2026 11:58:00 | cash_inflow | 200 | C / null | Ключ inflow_type отсутствует |

Баланс cash перед candidate: 300+1000-100+200=1400; прошлый reserve закрыт. Row 2 находится ровно на включённой границе 24h. Буквальный ожидаемый блок 0-26:

    [400, 0, 0, null, 1, 1400, 0, 2/7,
     1, 100, 1, 100, 0, 0, 100, 100, 4,
     1200, 7, 0, 0, 0, 200, 0, 2, null, 5/12]

Дроби обозначают математические ожидания float64, null - ожидаемую NaN mask. Единственный payment token, block 27-41:

    [1, ln(101), ln(301), null, 1, 0, 0, 1, 0, null, 1, 1, 0, 0, 0]

Возраст attempt равен 300 секундам, а не возрасту settle 240 секунд. Slots 1-7 содержат ровно padding из раздела 4. Inflow slots 0 и 1:

    inflow_0: [1, ln(201), ln(121), 0, 0, 0, 0, 1]
    inflow_1: [1, ln(1001), ln(86401), 0, 0, 0, 1, 0]

Inflow slots 2-3 - padding. Пример одновременно различает other, отсутствующий source и padding; не предполагает автоматического native collector отсутствующего source.

### 6.2. Reserve старше 30 дней

Candidate at=T. В полном prefix есть только attempt и reserve на 70, оба at=T-31d, с одним account/instruction; release/settle нет. Ожидается outstanding_reserved_minor=70, history_count_30d=0, attempt_count_24h=0; все payment/inflow slots - padding. Обрезание history до 30d ошибочно даст reserve=0. Текущая capacity берётся из locked счёта отдельно, не выводится из этого сокращённого примера.

### 6.3. Девятый attempt и пятый inflow

Девять cash attempts с разными instruction IDs имеют времена T-900s, T-800s, ..., T-100s, amount=1; auxiliary funding и outcomes отсутствуют. Восемь slots сохраняют события T-100s ... T-800s. У каждого сохранённого slot log_previous_gap_seconds=ln(101), gap_missing=0, включая slot 7: его predecessor T-900s присутствует в полном prefix. Поле payment_7_log_previous_gap_seconds имеет index 135. Aggregate attempt_count_24h=9, attempt_amount_24h=9.

Пять explicit unknown cash inflows amount=1,2,3,4,5 при T-300s,T-240s,T-180s,T-120s,T-60s дают token amounts 5,4,3,2. Inflow amount=1 не сохраняется token, но cash_inflow_24h=15 и unknown_inflow_24h=15. Не ограничивать aggregate history четырьмя rows.

### 6.4. Facility namespace и auxiliary funding

F - CreditFacility.pk; C - его связанный cash Account.pk; F != C. Collections: credit_account_ids={F}, owned_recipient_ids={C,C2}. Три прошлых attempts: F->C transfer at=T-300s; F->R purchase at=T-200s; C->C2 transfer at=T-100s. C2 - другой cash Account того же owner/world.

Первый attempt исключён из payment tokens; purchase и cash self-transfer сохранены, newest-first. У token purchase credit_account=1, у cash token=0; aggregate attempt_count_24h=3. Для purchase gap_missing=1: исключённый funding не становится его predecessor. Передача credit_account_ids={C} ошибочно меняет оба свойства, не обязательно вызывая exception.

### 6.5. Время, availability и поздние справочники

Candidate: at=T, financial sequence=20. Snapshot фактически увидел row A с PK=19, at=T; current attempt PK=20 не входит в history. Ожидается age(A)=0, и A учитывается как прошлое same-clock событие.

Row B с PK=30, at=T-1h, добавленный позднее, не входит в прошлый snapshot. Row C с PK=18, at=T+1s исключён по event time. Row D с PK=17, at=T-2h, который был uncommitted во время materialization, но commit позднее, не добавляется при replay. Повторный live query по PK не воспроизводит это отсутствие; saved actual-visible history воспроизводит.

Поздний settle к R не меняет сохранённый recipient_new. Позднее создание/изменение Account или CreditFacility не меняет frozen collections, credit flags или auxiliary exclusion. Row другого world при том же owner отвергается native scope boundary, а не попадает в canonical encoder.

### 6.6. Возврат без новой платёжной попытки

Пусть прошлый исполненный P2P A->B частично возвращён на 40 в момент T-60s, до нового candidate at=T. Это отдельный refund Payment Q. На стороне B journal получает refund(40,Q) и cash_outflow(40,Q); на стороне A - cash_inflow(40,Q,inflow_type=other). Остальные rows не меняются.

Ожидаемые приращения на стороне B: cash_outflow_24h +40, history_count_30d +2, attempt_count_24h +0, settled_count_24h +0. Payment tokens не пополняются возвратом. На стороне A: cash_inflow_24h +40, history_count_30d +1, unknown_inflow_24h +0; новейший inflow token равен [1, ln(41), ln(61), 0, 0, 0, 1, 0]. Если обе cash стороны принадлежат одному owner, его prefix содержит все три rows: cash_inflow_24h +40, cash_outflow_24h +40, history_count_30d +3. Текущая available фиксируется отдельно для source счёта.

Повтор того же refund idempotency key должен возвращать Q без новых rows и повторного движения денег. Старый refund Payment без полного набора соответствующих cash markers не становится полной history только из-за исключения refund из списка обычных attempts: admission должен явно отвергнуть этот пробел.

## 7. Admission и предел доказательства

У legacy route financial journal может иметь settle/cash movement без прежних attempt/reserve. Переключение такого World на B179 не восстанавливает отсутствующую историю: orphan outcomes не порождают payment tokens, а padding не имеет значения not-collected. У 179 нет отдельной mask общей неполноты history.

Минимальная область - квалифицированный локальный opt-in World с финансовым журналом от начала. Admission должен выявлять обычные Payment и CreditInstruction без matching financial attempt и отвергать перенос как неполный. Для analyst cash refund проверяются отдельные markers по account/instruction: refund и cash_outflow на стороне списания, cash_inflow на стороне зачисления. Отсутствие любого обязательного marker - неполная history для соответствующего owner; отсутствие attempt у правильно записанного refund допустимо. Наличие полного набора links/markers - необходимая локальная проверка, не доказательство полноты внешней банковской истории или исторического ownership. Backfill старых событий требует отдельно доказанного порядка и семантики; в этот контракт не включён.

Сбор snapshot, расчёт признаков, strict loader/inference, policy и денежные transitions имеют отдельную ответственность. Для cash и credit eligibility передаётся evaluator до model_score: при financial_eligible=false score отсутствует, а отказ из-за недостатка денег/кредита остаётся execution result. Нельзя выдавать model failure за low risk, недостаток средств за обнаруженный fraud или успешное подтверждение за доказанную законность. Все новые scored/not-scored/invalid случаи и ограничения native source фиксируются отдельно от исторической NR03 matrix. Полезность на APP/ATO, реальная банковская эффективность и выполнение quality gate этим документом не установлены.
