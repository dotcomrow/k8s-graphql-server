-- Run after applying graphql-async-bootstrap's DDL in a disposable database.
BEGIN;

INSERT INTO graphql.client_async_messages (request_id, client_id, handler, operation, metadata)
VALUES
  ('feedback-owner-test-preview', 'google:preview-user', 'signal-preview-feedback', 'submit',
    '{"graphql_protected_reply_topic_v1":"signal.preview.feedback.responses.v1"}'),
  ('feedback-owner-test-production', 'google:production-user', 'signal-production-feedback', 'submit',
    '{"graphql_protected_reply_topic_v1":"signal.production.feedback.responses.v1"}'),
  ('feedback-owner-test-cross-channel', 'google:preview-user', 'signal-preview-feedback', 'submit',
    '{"graphql_protected_reply_topic_v1":"signal.preview.feedback.responses.v1"}'),
  ('feedback-owner-test-unprotected', 'google:preview-user', 'signal-preview-feedback', 'submit', '{}'),
  ('feedback-owner-test-collision', 'google:different-user', 'signal-preview-feedback', 'submit',
    '{"graphql_protected_reply_topic_v1":"signal.preview.feedback.responses.v1"}'),
  ('feedback-owner-test-invalid', 'google:preview-user', 'signal-preview-feedback', 'submit',
    '{"graphql_protected_reply_topic_v1":"signal.preview.feedback.responses.v1"}');

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.preview.feedback.responses.v1', response_payload = '{"reference":"999000001"}'
WHERE request_id = 'feedback-owner-test-preview';

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.production.feedback.responses.v1', response_payload = '{"reference":"999000002"}'
WHERE request_id = 'feedback-owner-test-production';

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.production.feedback.responses.v1', response_payload = '{"reference":"999000003"}'
WHERE request_id = 'feedback-owner-test-cross-channel';

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.preview.feedback.responses.v1', response_payload = '{"reference":"999000004"}'
WHERE request_id = 'feedback-owner-test-unprotected';

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.preview.feedback.responses.v1', response_payload = '{"reference":"999000001"}'
WHERE request_id = 'feedback-owner-test-collision';

UPDATE graphql.client_async_messages
SET status = 'succeeded', kafka_topic = 'signal.preview.feedback.responses.v1', response_payload = '{"reference":"inadmissible"}'
WHERE request_id = 'feedback-owner-test-invalid';

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM graphql.signal_feedback_topic_owners
      WHERE topic_id = 999000001 AND owner_id = 'google:preview-user' AND release_channel = 'preview')
    OR NOT EXISTS (SELECT 1 FROM graphql.signal_feedback_topic_owners
      WHERE topic_id = 999000002 AND owner_id = 'google:production-user' AND release_channel = 'production')
    OR EXISTS (SELECT 1 FROM graphql.signal_feedback_topic_owners WHERE topic_id IN (999000003, 999000004))
  THEN
    RAISE EXCEPTION 'Invalid feedback topic ownership mappings';
  END IF;
END;
$$;

ROLLBACK;
