# Эксплуатация очередей и кеша

1. Проверьте службы командой `docker compose ps`. В разработке панель RabbitMQ доступна на http://127.0.0.1:15672.
2. Выполните `docker compose exec broker rabbitmqctl list_queues name messages_ready messages_unacknowledged consumers`. Обработчик опрашивает очереди через basic_get, поэтому число подписчиков может быть нулевым.
3. При росте очередей проверьте `docker compose logs --tail 100 worker`. Если публикации задерживаются, посчитайте строки event_outbox с published_at IS NULL. После восстановления брокера обработчик отправит их автоматически.
4. В очередях notifications.failed и cache.failed изучите reason, failure_kind, attempt и failed_at в режиме просмотра с возвратом сообщения. Исправьте причину. Повторите публикацию в исходную очередь через стандартный обмен с прежним телом и идентификатором, начав с attempt=1. После подтверждения результата удалите только разобранное сообщение из очереди отказов.
5. Проверьте Redis командой `docker compose exec cache redis-cli ping`. Срок действия отдельного ключа проверяйте через TTL reports:<дом>:<месяц>. При отказе Redis API читает расходы из базы.

## Проверка на отдельном стенде

В чистом проекте Compose задайте LAB_DB_PORT=35432. Запустите `docker compose -f compose.yaml -f compose.test.yaml up -d --build --wait db broker cache api`. Оставьте worker остановленным, поскольку тест сам читает очереди. Задайте LAB6_INTEGRATION=1 и выполните `uv run --locked pytest tests/test_lab6_delivery.py`. Используйте отдельные тома и свободные порты 35432, 35672 и 36379.
