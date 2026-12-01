# AML-TR01: frozen HI-to-LI transfer

Протокол подготовлен 09-10-2026 до первого LI model score. Он продолжает [AML-RP01](AML_RECEIVER_PREFIX_PROTOCOL.md), проверяет перенос уже обученных моделей и не разрешает их активацию в SafeFlow.

## Вопрос и неизменяемое решение

Сохраняется ли измеренный на HI-Small вклад истории получателя в более редкой разметке LI-Small при неизменных preprocessing, estimator и validation thresholds? Первичный кандидат - `hgb-bank_local`: семья HGB была выбрана по HI validation bank-local AP. Обязательные диагностические кандидаты - `hgb-payment`, `hgb-sender`, `hgb-global`. Это четыре имеющихся артефакта, без новых fits и без выбора другой семьи по LI.

Допускается только один дополнительный кандидат `hgb-sender-minus4`, если до LI scores завершены и зарегистрированы [currency ablation](AML_CURRENCY_ABLATION_PROTOCOL.md), её validation freeze и raw artifact. Он имеет sender view и ordered 12 features: исходные sender16 без `sender_mean_paid_log1p`, `amount_to_sender_mean_log1p`, `sender_currency_history_missing`, `sender_mean_zero`. Его роль - exploratory controlled ablation; первичный bank-local кандидат сохраняется. Этот runner не обучает ablation. Отсутствие optional пары registration/result не меняет четыре обязательных кандидата; произвольный пятый артефакт запрещён.

## Источник и scope

Источник - [IBM AML-Data](https://github.com/IBM/AML-Data), автор Erik Altman. Данные CDLA-Sharing-1.0; repository code Apache-2.0 имеет отдельные права. Version-pinned [LI-Small_Trans.csv v8](https://www.kaggle.com/api/v1/datasets/download/ealtman2019/ibm-transactions-for-anti-money-laundering-aml/LI-Small_Trans.csv?datasetVersionNumber=8): `650422357` bytes, SHA256 `f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d`. Source qualification, license copy, bounded range probe, download receipt и census сохраняются в локальном evidence; raw CSV и модели не публикуются.

Positional 11-column schema сохраняет два `Account`. Label `Is Laundering` - synthetic AML, не unauthorized payment, APP или stolen-password ATO. Самостоятельность source packet не доказывает независимость генератора или людей: HI/LI имеют одного автора/симулятор, возможное пересечение accounts неизвестно и не исследуется этим срезом. Timestamp имеет точность минуты; timezone и label arrival/revisions неизвестны. Paid amount/currency используются как распоряжение; received amount/currency запрещены как post-instruction outcome. Raw account/bank IDs нужны только для причинных ключей и не подаются модели.

Все LI aggregate labels по timestamp/format уже открыты при source qualification. В частности, primary ACH/Wire имеет `1024925` rows / `2477` positives. Этот протокол не называет их скрытым final. До freeze transfer registration LI model scores отсутствуют.

Primary history - 01-09-2022 00:00 до 11-09-2022 00:00, right exclusive, все payment formats: `6923826` rows / `3431` positives. Период зафиксирован до LI census из author-declared primary interval. Full source содержит `6924049` rows / `3565` positives. Tail имеет `223` ACH rows, `134` positives и `89` negatives; он исключён из features и evaluation. Буквальная старая декларация о целиком laundering tail не переносится на actual v8.

Target выбран до counts: только ACH/Wire. Source split support: 01-09-2022 - 05-09-2022 `520885/1137`, 06-09-2022 - 07-09-2022 `204350/547`, check 08-09-2022 - 10-09-2022 `299690/793` (rows/positives). Первые два интервала создают только причинную историю, не LI fitting или tuning. Check support по дням: `102379/292`, `148832/255`, `48479/246`. Wire check имеет `64574` negatives и ноль positives; все check positives - ACH. Wire recall/AP unsupported, а FP/FPR наблюдаемы. Pooled FPR раскрывается вместе с ACH/Wire breakdown, чтобы отрицательные Wire не скрывали ACH-specific FPR.

## Причинная проекция и frozen scoring

История начинается заново из LI; HI-to-LI joins отсутствуют. Неизменённый `aml_prefix.py` строит all-format prefix из строго прежних минут primary interval; current event и вся его минута исключены. Timestamp sorting не приписывает порядок внутри минут. Sender/payment views выбираются из той же bank-local проекции, receiver global строится отдельно и последовательно. Bank-local видит только прежние распоряжения, исходящие из банка текущего отправителя; global - ideal all-bank observation, не доказанная native доступность. Признаки и missing/coverage flags имеют исходный HI ordered contract.

Для четырёх исходных кандидатов селекторы берутся исключительно из HI `VALIDATION_FREEZE.json`; для optional - исключительно из его отдельного freeze. RESULT должен полностью сохранять stable freeze metadata и каждый frozen candidate field, включая features, validation, selectors, artifact SHA и успешный raw-to-model reload. Result используется для qualification, не для выбора новых thresholds.

Каждый frozen threshold сравнивается включительно (`score >= threshold`) целой tied-score группой. `null` остаётся `NO_ADMISSIBLE_VALIDATION_POINT`, а не успешным отсутствием alerts. Селекторы `fpr_001` и `strict` сохраняют первоначальные значения; LI не вызывает `select_operating_point` и не подбирает threshold, features или scenarios.

На полном check каждый artifact проходит один existing preprocessor `transform` и один estimator `predict_proba`. Ожидаются четыре completed load/transform/predict calls или пять с optional; fit/preprocess-fit = 0. Отдельный reload process не добавляется: эти exact raw artifacts уже прошли HI reload, а этот опыт проверяет их полный LI raw-feature transform/predict. Saved probabilities, row mapping и feature cache позволяют проверить diagnostics без новых predictions. Memory-intensive bank-local/global проекции последовательны; thread cap 4.

## Метрики и вывод

Для каждого кандидата публикуются pooled, каждый check day и ACH/Wire separately: support, AP, TP/FP/FN/TN, flags, precision, recall, corpus-negative FPR и frozen operating points. AP/recall при отсутствии positives - `null`, explicit `UNSUPPORTED_NO_POSITIVES`; это не отрицательное доказательство способности находить Wire laundering.

Первичный numeric gate `hgb-bank_local/strict`: recall >=60%, FPR <=0,5%, precision >=50% одновременно pooled и в каждом из трёх check days, с ненулевой positive/negative support и flags. Используются exact integer inequalities исходного `evaluate_operating_point`. Format reports описательные; unsupported Wire recall не подменяется нулём или успехом. Gate относится только к этому synthetic AML packet и не закрывает прежний P2P/ATO payment gate.

Primary receiver utility остаётся bank-local minus sender в `fpr_001`: pooled recall delta >=5 percentage points, delta >=0 в каждом check day, у обеих моделей actual FPR <=0,1% в каждом дне. AP и full operating-point counts обязательны независимо от прохождения utility. Global-minus-bank-local и sender-minus-payment диагностические. Optional sender-minus4 - отдельный controlled contrast к исходному sender, не смена primary. Его `dependence_signal` использует ровно criterion CA01: pooled original-sender recall минус minus4 recall >=5 percentage points и actual FPR <=0,1% у ОБЕИХ моделей в КАЖДОМ check day. Отрицательная recall delta в одном дне не закрывает этот pooled dependence criterion; daily deltas сохраняются для интерпретации. Все registered candidates сохраняются, включая negative/null results. Новый quality gain до actual scoring не заявляется.

## Admission, publication и воспроизведение

CLI имеет `register` и `run`. Оператор задаёт проверенный `$AML_PYTHON`, `$LI_SOURCE`, `$HI_EXPERIMENT`, fresh `$LI_ADMISSION` и fresh `$LI_OUTPUT`; локальные абсолютные пути остаются в local receipts, а не tracked protocol. Original HI registration - `docs/phase4/AML_RECEIVER_PREFIX_REGISTRATION.json`, exact SHA256 `af27676c89731379992f76b29b7b971fa81e399c5add0b71a96ac19dda6eded2`. Raw HI RESULT из experiment и его опубликованная копия должны иметь одинаковые bytes. Optional paths добавляются парой `--currency-ablation-registration` / `--currency-ablation-result` после собственного fit/freeze.

```powershell
& $AML_PYTHON -B scripts/phase4/aml_transfer_check.py register --source $LI_SOURCE --hi-registration docs/phase4/AML_RECEIVER_PREFIX_REGISTRATION.json --hi-result "$HI_EXPERIMENT/RESULT.json" --hi-freeze "$HI_EXPERIMENT/VALIDATION_FREEZE.json" --hi-model-root $HI_EXPERIMENT --evidence-root $LI_ADMISSION --output docs/phase4/AML_TRANSFER_REGISTRATION.json
```

Register не открывает model objects. Он проверяет original HI source/runtime/producer pins, HI RESULT/FREEZE consistency, selected family/features/reload, exact raw model hashes; optional проходит тот же origin/freeze/feature contract. HI RESULT raw bytes обязаны совпасть с опубликованным `docs/phase4/AML_RECEIVER_PREFIX_RESULT.json`, accepted SHA256 `ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695`. Optional RESULT аналогично связан с `docs/phase4/AML_CURRENCY_ABLATION_RESULT.json`, accepted SHA256 `44f635350a690bb16f025277a85951aab1a891d08f2d49d096177f64001286f6`. Согласованное изменение local RESULT и FREEZE не создаёт новый допустимый origin. Обе опубликованные копии входят в readonly producer/snapshot pins соответствующего packet. В новую local snapshot копируются исходные registration/result/freezes и четыре/пять owned artifacts, immutable HI producer и transfer/optional producer files. Сохраняются full runtime manifest, portable relative input descriptors, source bytes/SHA, public SHA snapshot manifest и registration receipt. Source identity проверяется по полному raw SHA, не только prefix. Existing registration или evidence path отклоняется до input access; неизвестные файлы не перезаписываются.

Producer/tests/protocol и machine registration публикуются до первого LI model call. После публикации оператор независимо передаёт exact raw registration SHA:

```powershell
& $AML_PYTHON -B scripts/phase4/aml_transfer_check.py run --registration docs/phase4/AML_TRANSFER_REGISTRATION.json --registration-sha256 $LI_REGISTRATION_SHA --source $LI_SOURCE --evidence-root $LI_ADMISSION --output $LI_OUTPUT
```

Run проверяет registration bytes, current/source-snapshot pins, runtime, raw input manifest, accepted published RESULT hashes и source SHA: admission; после materialization до первого load/predict; перед каждым artifact load; final. Optional origin source pins также неизменны. Непосредственно перед deserialization raw model читается в память, проверяются размер и SHA этого буфера; joblib получает `BytesIO` именно проверенных bytes. Повторное открытие model path после hash verification запрещено. Full source validation отбрасывает invalid schema/timestamps/labels до scoring; actual primary/split/day census обязан совпасть с qualification. После materialization exact row IDs/order всех target projections проверяются по raw mapping.

Fresh execution path создаётся exclusive; prior outputs сохраняются. Attempted/completed load/transform/predict calls и wall times обновляются до/после каждого вызова в `CHECKPOINT.json`. Failure сохраняет `FAILED_RETAINED_EVIDENCE`, stage, error, completed counts и `FAILURE_RECEIPT.json`; partial собственные outputs остаются для диагностики. Успех сохраняет `RESULT.json`, scored NPZ для каждого кандидата, `row-mapping.npz`, `features-check.npz`, `FEATURE_PROVENANCE.json`, raw output hashes и final admission PASS. В stdout только compact stage summaries. Runtime/setup/metadata failure не объявляется scientific negative.

После frozen run - анализ transfer failure/gain и независимый review. Виденный LI check не используется снова для tuning или как новый protected final. Даже положительный результат ограничен synthetic same-generator domain shift; независимый real-bank deployment, native scoring, consent truth и prevention остаются отдельными незавершёнными задачами.
