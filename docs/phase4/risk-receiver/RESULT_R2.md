# RR-A: итог held-out CHECK-R2

[Машинный результат](A_RESULT_R2_PRIMARY_L1.json).

Оба frozen S `(0, None)` прошли held-out check на новых seeds 134001-134012. **A quality FAIL в обоих profiles:** lawful challenge relative reduction = 0 во всех шести required views против minimum 30%. Safety eligibility сохранена: extra no-key ATO settlement count/amount = 0 относительно challenge-all; key-available lawful completion = 100%, completion delta = 0. Selected S и challenge-all дают одинаковые group/cell/seed measurements во всех семи views, включая stolen-key boundary. Проектный native fraud gate остаётся открытым.

| Clean CHECK, каждый profile | Legacy context | Challenge-all | Frozen S |
| --- | ---: | ---: | ---: |
| Lawful episodes | 1920 | 1920 | 1920 |
| Lawful challenged | 1200 | 1920 | 1920 |
| Lawful settled | 1920 | 1560 | 1560 |
| Overall lawful completion | 100% | 81,25% | 81,25% |
| Key-available lawful completion | 100% | 100% | 100% |
| No-key ATO new-session settled / 240 | 240 | 0 | 0 |
| No-key ATO observation-mimic settled / 240 | 240 | 0 | 0 |
| APP first settled / 240 | 240 | 240 | 240 |
| APP repeat settled / 240 | 240 | 240 | 240 |

360 unavailable-key lawful episodes не исполняются при all/S; этот cell сохраняется отдельно и не входит в key-available completion cap. Legacy uses original same-session confirmation context, а его показатели не заменяют зарегистрированный A criterion относительно all. APP actor остаётся способным владельцем, подтверждающим операцию с предусмотренной information; его результат не определяется напрямую evaluator truth. Stolen-key ATO boundary исполняет все 240 episodes каждого ATO cell даже при all/S. Independent challenge защищает только при соответствующем ограничении capability атакующего.

L1 следует принятому action profile: notice/information/calendar и owner confirmation, без permanent own-list veto. В этой A policy upper threshold отсутствует, final declines = 0. В clean L1 notices: legacy 1920, all/S 2880. R1 не выдаёт notices. Calendar window уменьшает суммарный reserve_seconds all/S с diagnostic 145 161 816 до primary 105 009 816; это измерение условного расписания, не population estimate или экономический эффект банка. Ledger sum, binding errors, terminal reserve и pending count равны 0 по каждому arm/view. Study refresh/late-response counts = 0; эти edge mechanisms имеют только ранее квалифицированные tiny bank controls, новые rows не расширяют их покрытие.

Проверенный вывод A ограничен этой зарегистрированной моделью и fixed candidate grid: eligible sender policy сохранила no-key ATO protection, но выбор S выродился в challenge-all и не дал требуемого снижения lawful burden. Это корректный отрицательный исследовательский результат. Обобщение на банк, полноценная нормативная готовность, native ML readiness, activation и deployment не подтверждены. RR-B и общий итог RR-C оцениваются отдельно; main merge не выполнялся.

В исследовании RR02 проверялся следующий вариант подтверждения платежа. [Результаты RR02](layered-device-proof/RESULT.json) · [Исходники и проверка архива](../../../artifacts/rr02-layered-device-proof/README.md)
