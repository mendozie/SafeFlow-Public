export const labMessages: Record<string, string> = {
  compatible_saved_scores_required:
    "В этом наборе нет совместимых сохранённых оценок модели. Выберите запуск с ML или проверяйте правила.",
  incompatible_saved_rule_or_feature_version:
    "Версия сохранённых признаков или правил не подходит для этого пересчёта.",
  changed_observations_require_new_model_scores:
    "После отключения сведений нужны новые оценки модели. На сохранённых scores такой опыт недоступен.",
  final_test_tuning_forbidden:
    "Финальные данные нельзя использовать для подбора настроек. Выберите учебный или проверочный набор.",
  saved_feature_parity_failed:
    "Повторный расчёт признаков не совпал с сохранённым. Опыт остановлен без замены исходного результата.",
  compatible_saved_features_required:
    "Для пересчёта не хватает совместимых сохранённых признаков.",
  missing_feature_timezone:
    "В исходном наборе не сохранён часовой пояс расчёта признаков.",
  focus_event_not_in_selected_rows:
    "Выбранная операция не входит в текущий срез. Выберите её заново.",
  recovery_exhausted:
    "Восстановление после остановки worker исчерпало число попыток. Можно повторить опыт отдельным запуском.",
}
export function labFailureMessage(code: string | null) {
  return code
    ? (labMessages[code] ??
        "Опыт завершился ошибкой. Исходные данные сохранены; подробности есть в записи опыта.")
    : "Опыт завершился ошибкой."
}
