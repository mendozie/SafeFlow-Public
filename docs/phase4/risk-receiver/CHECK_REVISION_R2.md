# RR01-CHECK-R2: новый финальный набор после невалидного unit dispatch

Дата: 13-10-2026. Дополнение сохраняется до первой действительной development/selection. [Исходный R1](REGISTRATION.json) и [L1](LEGAL_PROFILE.json) неизменны. [Машинное дополнение](CHECK_REVISION_R2.json) меняет только primary check seeds и требования изоляции unit-контекста.

## Причина

Admission regression создала фиктивные qualification/joint/freezing fixtures, чтобы проверить отказ development-freeze до check generation. Production loader тогда не проверял `freeze.split == selection`, а unit test не перехватил настоящий generator. Проверка запустила исходный check generator и частичный runner. Процесс остановлен; семь файлов, их размеры/SHA и два этапа одного incident receipt сохранены отдельно. Worker сообщает, что protected labels/scores вручную не просматривались. Это сообщение не используется как основание сохранить primary статус старого набора: порядок замораживания A/B был нарушен.

Исходные seeds `133001..133012` исключаются из primary оценки. Их inputs, raw, fixture freeze и промежуточные результаты остаются INVALID, не scientific FAIL/PASS, не источник выбора thresholds и не допустимый cached run. Механизм C3 квалифицирован отдельно; это не завершённый RR-A/RR-B outcome. Исправленный split guard проверен до generator dispatch. Отдельный запрет full registered check generation/decoding в обычном unit-контексте нужен, чтобы следующий отсутствующий mock снова не открыл настоящий финальный набор.

## Новое сравнение

Fresh check seeds: `134001..134012`, двенадцать seeds по 240 независимых target worlds/components, всего 2880 targets. Development `131001..131006` и selection `132001..132006` не меняются и ещё не исполнялись. Scores/weights, девять threshold pairs, actor response, five arms, оба action profiles, source stresses, support и gates R1/L1 сохраняются. Новые check worlds не пересекаются с исходными split seeds либо RR02 `141/142/143`.

Effective registration - R1 + L1 + RR01-CHECK-R2. Producer pins должны включать этот файл и JSON; loader/support проверяют именно новую role mapping. После технической qualification и source freeze можно исполнить development/selection обоих profiles. Каждый S замораживается отдельно; B uses those exact saved sources/inputs. Check generation, decode и execution требуют joint-ready receipt root с current qualification и frozen A/B обоих profiles. Наличие строки `status` в unit fixture не разрешает настоящий protected run.

Ordinary unit tests используют opaque/controlseed data и dispatch sentinels. Они не создают и не декодируют full registered check, даже если проверяют положительную ветку admission с fixture receipts. Отдельные tiny protocol/native-bank controls сохраняются вне study seeds. Существующие check artifacts не перезаписывают; ошибочная версия и её источник остаются воспроизводимыми по сохранённым hashes.

Эта замена устраняет нарушение порядка испытания и выполнена без отбора по измеренному качеству: действительных development/selection/check результатов на момент решения нет, показатели нового набора неизвестны. Новая случайность может изменить числа; это не основание выбирать ещё один check. First final оценивается только на новом зарегистрированном наборе; original native fraud gate остаётся OPEN. Main, activation и deployment исключены.
