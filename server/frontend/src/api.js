const root = '/api/v1';

export async function request(path, { body, ...options } = {}) {
  const form = body instanceof FormData;
  const response = await fetch(root + path, {
    ...options,
    headers: body && !form ? { 'Content-Type': 'application/json' } : {},
    body: form ? body : JSON.stringify(body),
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    if (response.status === 405) {
      throw new Error('API 请求未被接受，请检查 /api 是否代理到 FastAPI');
    }
    if (response.status === 401) window.dispatchEvent(new Event('unauthorized'));
    throw new Error(typeof detail === 'string' ? detail : '请求失败，请检查输入或服务状态');
  }
  return response;
}

export async function api(path, options) {
  return (await request(path, options)).json();
}

export async function stream(path, body, onEvent) {
  const response = await request(path, { method: 'POST', body });
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('该请求已提交，请刷新会话查看结果');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = '';
  let done = false;
  try {
    for (;;) {
      const part = await reader.read();
      if (part.done) break;
      pending += part.value;
      let boundary = pending.indexOf('\n\n');
      while (boundary !== -1) {
        const [name, data] = pending.slice(0, boundary).split('\n');
        pending = pending.slice(boundary + 2);
        const type = name.slice(7);
        const payload = JSON.parse(data.slice(6));
        if (type === 'error') throw new Error(payload.message);
        if (type === 'done') done = true;
        onEvent(type, payload);
        boundary = pending.indexOf('\n\n');
      }
    }
    if (!done) throw new Error('对话连接已中断');
  } finally {
    await reader.cancel().catch(() => {});
  }
}
