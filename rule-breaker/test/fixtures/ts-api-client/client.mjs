export class ClientError extends Error {
  constructor(category) {
    super(category);
    this.category = category;
  }
}

export async function requestItem(baseUrl, input, timeoutMs = 500) {
  if (!Number.isSafeInteger(input?.id) || input.id <= 0) throw new ClientError('invalid_request_dto');
  const key = process.env.EXAMPLE_API_KEY;
  if (!key) throw new ClientError('missing_env_key');
  let response;
  let body;
  try {
    const signal = AbortSignal.timeout(timeoutMs);
    response = await fetch(new URL('/items', baseUrl), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'x-example-key': key },
      body: JSON.stringify({ id: input.id }),
      signal,
      redirect: 'error',
    });
    if (response.status === 401 || response.status === 403) throw new ClientError('provider_auth_denied');
    if (response.status === 429) throw new ClientError('provider_rate_limited');
    if (!response.ok) throw new ClientError('http_error');
    body = await response.json();
  } catch (error) {
    if (error.name === 'TimeoutError' || error.name === 'AbortError') throw new ClientError('timeout');
    if (error instanceof SyntaxError) throw new ClientError('invalid_response_dto');
    throw error;
  }
  if (body?.id !== input.id || typeof body?.name !== 'string' || !body.name.trim()) {
    throw new ClientError('invalid_response_dto');
  }
  return { id: body.id, name: body.name };
}
