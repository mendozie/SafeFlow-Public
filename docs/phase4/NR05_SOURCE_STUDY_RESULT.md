# NR05-S1: отрицательный результат проверки источника

Опыт остановлен по заранее заданному критерию для отрицательного контроля (`null_position`, p = 0,001 при α = 0,01). Обучения не было. Представленные ниже таблицы составлены после остановки по сохранённым данным. [Машинный результат](NR05_SOURCE_STUDY_RESULT.json).

## Данные и измерения

Три roots, 576 underlying account components, 11520 canonical probes, 161280 проекций в 14 regimes, 24480 canonical settlements и 57 features.
Probes, проекции, перекрывающиеся окна и lawful/APP/ATO counterfactual twins парные; их нельзя считать дополнительными независимыми случаями.
First означает один candidate на component (576), all - двадцать (11520). Все root/regime/window/direction и численные support counts сохранены в JSON.
Recovery = сумма полученных records / сумма canonical records на тех же probes; это record/assessment exposures, а не доля fraud и не банковское качество.

| Regime | Incoming first 1h: delivered/canonical | Recovery | Complete / known zero / partial / unknown observed |
|---|---:|---:|---:|
| absent | 0/1296 | 0.00% | 0 / 0 / 0 / 576 |
| local | 0/1296 | 0.00% | 0 / 0 / 576 / 0 |
| bank | 955/1296 | 73.69% | 267 / 131 / 309 / 0 |
| shared_full | 1296/1296 | 100.00% | 576 / 288 / 0 / 0 |
| coverage25 | 263/1296 | 20.29% | 129 / 76 / 447 / 0 |
| coverage50 | 673/1296 | 51.93% | 306 / 151 / 270 / 0 |
| lag5m | 1296/1296 | 100.00% | 0 / 0 / 576 / 0 |
| lag6h | 0/1296 | 0.00% | 0 / 0 / 576 / 0 |
| lag24h | 0/1296 | 0.00% | 0 / 0 / 576 / 0 |
| lag5m_loss | 1238/1296 | 95.52% | 0 / 0 / 576 / 0 |
| lag5m_unknown | 1243/1296 | 95.91% | 0 / 0 / 576 / 0 |
| combined | 609/1296 | 46.99% | 0 / 0 / 576 / 0 |
| stale | 788/1296 | 60.80% | 0 / 0 / 576 / 0 |
| late | 0/1296 | 0.00% | 0 / 0 / 0 / 576 |

Known zero является подмножеством complete; partial включает observed zero. Unknown observed отделён от unknown total.
Denominator 1296 в incoming first 1h - сумма records на 576 first probes: 288 probes имеют count=0, 144 - count=1, 144 - count=8. Это не 1296 probes, scalar cells или fraud cases.
Unknown delivery засчитывается как ноль только в числителе recovery; это не установленная пустая история.
Paired shared_full-local increments по каждому root, first/all и окну сохранены отдельно. Корректность source recovery не доказывает fraud association.

![Recovery](figures/NR05_SOURCE_STUDY_RECOVERY.png)

График показывает first/all incoming/outgoing pooled ratios по трём окнам; панели имеют разные denominators.

![First availability](figures/NR05_SOURCE_STUDY_AVAILABILITY.png)

График использует all probes, окно 24h. Late arrival, stale snapshot и late source - сохранённые причины; scope, loss, retention и unknown могут давать дополнительные пропуски.

## Controls и остановка

| Panel | Observed maximum | p | Gate |
|---|---:|---:|---|
| null_source | 2.864575292 | 0.454 | passed |
| null_position | 5.029215719 | 0.001 | failed |
| positive_source | 13.564659966 | 0.001 | passed |
| positive_position | 60.398675482 | 0.001 | passed |

![Controls](figures/NR05_SOURCE_STUDY_CONTROLS.png)

Для каждого panel сохранены исходные 999 draws. Графики переиспользуют saved arrays; новых randomizations нет.
Diagnostic labels не являются fraud truth. Два positive controls passed не отменяют failed negative control; union bound для двух null panels - 0,02.
Ограниченный независимый read-only пересчёт saved null assignments воспроизвёл p-values; max statistic difference 3,54e-14.
Точный winning numerator=-388, variance=5952, T²=9409/372 восстановлен отдельно. В проверенной части вычислительная ошибка не установлена.
