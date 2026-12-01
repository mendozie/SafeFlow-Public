# Сторонние материалы

Собственный код SafeFlow распространяется по [Apache License 2.0](LICENSE). У шрифта, иконок и компонентов интерфейса свои условия.

| Материал | Где используется | Авторство и лицензия |
| --- | --- | --- |
| Inter | Интерфейс и шрифт, встроенный в PDF-квитанции | The Inter Project Authors. [SIL Open Font License 1.1](design/phase1/workspace/assets/OFL-Inter.txt) |
| shadcn/ui | Исходники элементов интерфейса в `design/phase1/components/src/components/ui/` | shadcn. [MIT](design/phase1/components/SHADCN-LICENSE.md) |
| Lucide и Feather | Иконки интерфейса из пакета `lucide-react` | Lucide Icons and Contributors (ISC), Cole Bemis (MIT для иконок из Feather). [Полный текст уведомлений](licenses/Lucide.txt) |

Остальные зависимости Python и npm устанавливаются из реестров пакетов. Их лицензии входят в соответствующие дистрибутивы.

## Внешние данные

Стенд генерирует учебные операции локально. Для отдельного эксперимента с карточными транзакциями исследователь может самостоятельно получить набор **Credit Card Fraud Detection** (Machine Learning Group, Université libre de Bruxelles, совместно с Worldline). Для базы действует ODbL 1.0, для её содержимого - DbCL 1.0. [Страница набора](https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud) · [ODbL](https://opendatacommons.org/licenses/odbl/1-0/) · [DbCL](https://opendatacommons.org/licenses/dbcl/1-0/)

Для экспериментов AML использованы отдельные синтетические корпуса IBM с пометкой `Is Laundering`. Автор распространяет сами данные по CDLA-Sharing-1.0. Опубликованные сводные показатели рассчитаны по этим корпусам. [Репозиторий IBM AML-Data](https://github.com/IBM/AML-Data) · [Условия CDLA-Sharing-1.0](https://cdla.dev/sharing-1-0/)
