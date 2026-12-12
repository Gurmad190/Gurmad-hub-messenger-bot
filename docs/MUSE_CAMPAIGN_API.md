# Muse AI → Gurmad Messenger Bot campaign API

This API lets an approved publisher (for example, Muse AI) register freely chosen keywords for one Facebook Page post. Keywords are not global: the bot checks the webhook's `post_id` and only searches that post's campaign.

## Register or update a post campaign

Call this immediately after Facebook publishing returns the post ID, before the post is promoted or announced.

`POST /api/campaigns`

Headers:

- `Authorization: Bearer <CAMPAIGN_API_TOKEN>`
- `Content-Type: application/json`

Example body:

```json
{
  "post_id": "PAGE_ID_POST_ID",
  "keywords": ["AI", "tools", "AI tools"],
  "dm_text": "Mahadsanid! Halkan ka hel liiska AI tools: https://example.com/ai-tools",
  "public_reply": "Mahadsanid! Waxaan kuugu dirnay agabka Messenger-ka. Fadlan eeg inbox-kaaga.",
  "active": true
}
```

A successful request returns HTTP 201. Registering the same `post_id` again updates its campaign, so retries do not create duplicate campaign records.

### Matching behaviour

- Matching is case-insensitive.
- A keyword or phrase must match as a whole word/phrase. For example, `AI` does not match the letters inside `EMAIL`.
- Each post has its own keywords and message. The same keyword can safely be reused on another post with a different resource.
- A matching comment triggers the configured public reply and private Messenger reply.
- If `public_reply` is an empty string, only the private reply is sent.
- Set `active: false` to pause a campaign without deleting it.

## Muse publishing sequence

1. Draft the Facebook post, keywords, public reply, and private message.
2. Publish the post through the approved Facebook publishing integration.
3. Capture the exact Page post ID returned by Facebook.
4. Call `POST /api/campaigns` with that post ID and the campaign content.
5. If registration fails, retry registration for the same post ID. Do not publish the same post again just to retry registration.
6. Only then mark the publishing workflow complete.

The campaign API is separate from Facebook publishing. This bot does not publish posts.

## Required environment variables

| Variable | Purpose |
|---|---|
| `CAMPAIGN_API_TOKEN` | Secret used by Muse/approved publisher to register campaigns |
| `DATABASE_URL` | PostgreSQL connection string; recommended for durable production storage |
| `GRAPH_API_VERSION` | Defaults to `v27.0` |
| `PAGE_ACCESS_TOKEN` | Page token used for comment replies and Messenger |
| `VERIFY_TOKEN` | Meta webhook verification secret |
| `OPENAI_API_KEY` | Enables AI fallback for direct Messenger conversations |
| `OPENAI_MODEL` | Defaults to `gpt-4o-mini` |

Generate a strong campaign token, for example:

```bash
openssl rand -hex 32
```

Do not put tokens in GitHub, post content, or this API request body. Store them as Render environment secrets.

SQLite is used automatically for local development if `DATABASE_URL` is absent. On Render, the local filesystem may be ephemeral; configure a managed PostgreSQL database (for example, Neon) before relying on persistent campaigns or duplicate-event protection.

## Meta setup checklist

- Subscribe the Meta app to the Page's `feed` webhook field for comment events.
- Subscribe the Messenger webhook fields needed for incoming messages and postbacks.
- Use a Page access token with the Page tasks and permissions required by the selected use case.
- Public comment replies use `POST /{comment-id}/comments`; Meta documents `pages_manage_engagement` and the Page's `MODERATE` task for publishing comments.
- Private replies use Meta's comment private-reply endpoint. Meta limits a private reply to one message and requires it to be sent within seven days of the comment.
- Test with a real Page post and a test account before production use.

## Current scope and limits

- The bot handles comment replies and direct Messenger conversations; it does not publish Facebook posts.
- Direct Messenger conversations use the existing FAQ/menu flow first, then the OpenAI answer fallback when configured.
- This change does not configure Meta permissions, create a database, add Render secrets, or deploy the service.
- The current inquiry log remains a local JSONL file. Move it to the database before relying on it for production lead retention.
