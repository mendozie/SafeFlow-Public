# AML-LIC01: увеличение числа итераций HGB на LI

## Вопрос и результат

Достаточно ли увеличить число boosting iterations, чтобы улучшить распознавание поздних операций при неизменных входах и остальных параметрах? Более долгий fit резко повысил in-sample AP, но снизил AP validation и позднего check. Это поддерживает проблему обобщения данной модели и ослабляет версию, что для цели достаточно простого увеличения iterations. Причина не устанавливается единственно: time/source shift, case dependence, представление и balanced log-loss остаются возможными. AP train не является независимой проверкой качества.

| Split | Sender16 HGB160 AP | Sender16 HGB640 AP |
| --- | ---: | ---: |
| train | 0,358187 | 0,915655 |
| validation | 0,263748 | 0,256759 |
| development-check | 0,254249 | 0,236047 |

Primary strict gate - **FAIL**. В pooled и каждый check day recall ниже 60%; новый candidate проверялся самостоятельно, без условия допустимости failing baseline. При этом precision и corpus-negative FPR нового strict point соответствуют своим bounds. Уменьшение alerts само по себе не подтверждает улучшение ranking.

| Strict scope | TP | FP | Recall | Corpus-negative FPR | Precision | Gate |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| pooled | 145 | 93 | 18,2850% | 0,0311% | 60,9244% | FAIL |
| 8 | 51 | 33 | 17,4658% | 0,0323% | 60,7143% | FAIL |
| 9 | 52 | 24 | 20,3922% | 0,0162% | 68,4211% | FAIL |
| 10 | 42 | 36 | 17,0732% | 0,0746% | 53,8462% | FAIL |

## Frozen operating points и actual burdens

| Point | LI640 validation-only threshold | Check TP/FP | Check recall | Check precision |
| --- | ---: | ---: | ---: | ---: |
| fpr_001 | 0,8754285243397361 | 165/308 | 20,8071% | 34,8837% |
| strict | 0,9377202279283795 | 145/93 | 18,2850% | 60,9244% |

First point validation daily FPR≤0,001 не перенёсся полностью: check pooled FPR 0,1030%, day10 0,2529%. Strict selectors по-прежнему требуют validation daily FPR≤0,005 и precision≥0,50; thresholds определены до child reload/freeze/check. Wire содержит 64574 check negatives и 0 positives: recall/precision неподдержаны, нулевые тревоги не являются обнаружением fraud. ACH check содержит 235116 rows/793 positives; breakdown остаётся в raw result.

| Descriptive comparison LI640−LI160 | ΔTP | ΔFP | Rescued positives | Lost positives |
| --- | ---: | ---: | ---: | ---: |
| fpr_001 | -6 | 30 | 18 | 24 |
| strict | -10 | -63 | 12 | 22 |

Разные frozen thresholds дают разную actual нагрузку; это описательное comparison без same-burden claim. Check AP delta -0,0182016709209051. Более высокая strict precision при меньших TP/FP не подменяет recall 60% или общий quality gate.
