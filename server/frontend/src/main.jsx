import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  App, Alert, Button, Card, ConfigProvider, Drawer, Empty, Form, Input,
  Layout, List, Menu, Modal, Select, Space, Switch, Table, Tabs, Tag, Typography, Upload,
} from 'antd';
import { AppstoreOutlined, DatabaseOutlined, MessageOutlined, UploadOutlined } from '@ant-design/icons';
import zhCN from 'antd/locale/zh_CN';
import Markdown from 'react-markdown';
import { api, stream } from './api.js';
import './style.css';

const { Title, Text } = Typography;
const options = (items) => items.map(({ id, name }) => ({ value: id, label: name }));
const kinds = { chat: '对话', intent: '意图识别', embedding: 'Embedding' };
const states = { pending: '待处理', processing: '处理中', ready: '可用', failed: '失败' };

function useLoad(path, interval = 0) {
  const [loaded, setLoaded] = useState(null);
  const { message } = App.useApp();
  const reload = async () => {
    if (path) setLoaded({ path, items: await api(path) });
  };
  useEffect(() => {
    let live = true;
    if (!path) return;
    const fetchItems = () => api(path)
      .then((result) => { if (live) setLoaded({ path, items: result }); })
      .catch((error) => { if (live) message.error(error.message); });
    fetchItems();
    const timer = interval && setInterval(fetchItems, interval);
    return () => { live = false; clearInterval(timer); };
  }, [path, interval]);
  return [loaded && loaded.path === path ? loaded.items : [], reload];
}

function Models() {
  const [models, reload] = useLoad('/models');
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [testing, setTesting] = useState(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState(null);
  async function save(body) {
    setSaving(true);
    try {
      await api(editing ? `/models/${editing}` : '/models', { method: editing ? 'PATCH' : 'POST', body });
      setEditing(null);
      form.resetFields();
      await reload();
    } catch (error) { message.error(error.message); }
    finally { setSaving(false); }
  }
  async function test(id) {
    setTesting(id);
    try {
      const { intent, dimensions, reply } = await api(`/models/${id}/test`, { method: 'POST' });
      message.success(intent ? `意图：${intent}` : dimensions ? `维度：${dimensions}` : reply || '连接成功');
    } catch (error) { message.error(error.message); }
    finally { setTesting(null); }
  }
  return <>
    <Title level={2}>模型管理</Title>
    <Card title={editing ? "编辑模型" : "添加模型"}>
      <Form form={form} layout="vertical" onFinish={save} initialValues={{ base_url: 'http://localhost:11434/v1', kind: 'chat' }}>
        <div className="fields">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="kind" label="用途"><Select options={Object.entries(kinds).map(([value, label]) => ({ value, label }))} /></Form.Item>
          <Form.Item name="base_url" label="接口地址" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="model" label="模型名" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="key_env" label="凭据环境变量"><Input placeholder="本地 Ollama 可留空" /></Form.Item>
        </div>
        <Space>
          <Button type="primary" htmlType="submit" loading={saving}>保存模型</Button>
          {editing && <Button disabled={saving} onClick={() => { setEditing(null); form.resetFields(); }}>取消</Button>}
        </Space>
      </Form>
    </Card>
    <Table rowKey="id" dataSource={models} columns={[
      { title: '名称', dataIndex: 'name' }, { title: '用途', dataIndex: 'kind', render: (value) => kinds[value] },
      { title: '模型名', dataIndex: 'model' }, { title: '接口地址', dataIndex: 'base_url' },
      { title: '操作', render: (_, row) => <Space>
        <Button onClick={() => { setEditing(row.id); form.setFieldsValue(row); }}>编辑</Button>
        <Button onClick={() => test(row.id)} loading={testing === row.id}>测试</Button>
      </Space> },
    ]} />
  </>;
}

function Knowledge() {
  const [models] = useLoad('/models');
  const [libraries, reload] = useLoad('/knowledge-bases');
  const [selected, setSelected] = useState();
  const [docs, reloadDocs] = useLoad(selected ? `/knowledge-bases/${selected}/documents` : null, 2500);
  const [preview, setPreview] = useState(null);
  const [editorForm] = Form.useForm();
  const [libraryForm] = Form.useForm();
  const [editor, setEditor] = useState(null);
  const [libraryEditor, setLibraryEditor] = useState(null);
  const [savingDoc, setSavingDoc] = useState(false);
  const [savingLibrary, setSavingLibrary] = useState(false);
  const library = libraries.find((item) => item.id === selected);
  const { message, modal } = App.useApp();
  async function action(callback) {
    try { return await callback(); }
    catch (error) { message.error(error.message); }
  }
  async function saveDocument(body) {
    setSavingDoc(true);
    try {
      const path = editor.id
        ? `/documents/${editor.id}/content`
        : `/knowledge-bases/${editor.kbId}/documents/text`;
      await api(path, { method: editor.id ? 'PUT' : 'POST', body });
      setEditor(null);
      await reloadDocs();
      message.success('文档已保存');
    } catch (error) { message.error(error.message); }
    finally { setSavingDoc(false); }
  }
  function openLibraryEditor(item) {
    libraryForm.setFieldsValue(item ? {
      name: item.name, description: item.description, embedding_id: item.embedding_id,
    } : { name: '', description: '', embedding_id: undefined });
    setLibraryEditor(item || {});
  }
  async function saveLibrary(body) {
    setSavingLibrary(true);
    try {
      const editing = Boolean(libraryEditor.id);
      const path = editing ? `/knowledge-bases/${libraryEditor.id}` : '/knowledge-bases';
      const saved = await api(path, { method: editing ? 'PATCH' : 'POST', body });
      setLibraryEditor(null);
      await reload();
      if (!editing) setSelected(saved.id);
      message.success(editing ? '知识库已更新' : '知识库已创建');
    } catch (error) { message.error(error.message); }
    finally { setSavingLibrary(false); }
  }
  function removeLibrary(item) {
    modal.confirm({
      title: `删除「${item.name}」？`,
      content: '会删除这个知识库及其中全部文档、FAQ 和向量。历史对话会保留，并解除与此知识库的关联。',
      okText: '删除知识库', okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await api(`/knowledge-bases/${item.id}`, { method: 'DELETE' });
          if (item.id === selected) setSelected(undefined);
          await reload();
          message.success('知识库已删除');
        } catch (error) { message.error(error.message); throw error; }
      },
    });
  }
  return <>
    {library ? <>
      <Button type="link" className="library-back" onClick={() => {
        setSelected(undefined);
        action(reload);
      }}>返回知识库</Button>
      <div className="section-heading">
        <div>
          <Title level={2}>{library.name}</Title>
          {library.description && <Text type="secondary">{library.description}</Text>}
        </div>
        <Space wrap>
          <Button onClick={() => openLibraryEditor(library)}>编辑知识库</Button>
          <Button danger onClick={() => removeLibrary(library)}>删除知识库</Button>
        </Space>
      </div>
      <Tabs key={selected} items={[
      { key: 'documents', label: '文档', children: <>
      <div className="section-toolbar">
      <Text type="secondary">文档会切片和检索，作为对话回答的依据。</Text>
      <Space wrap>
      <Button type="primary" onClick={() => {
        editorForm.setFieldsValue({ name: '', content: '' });
        setEditor({ kbId: selected });
      }}>新建文档</Button>
      <Upload accept=".txt,.md,.pdf,.docx" showUploadList={false} disabled={!selected} customRequest={async ({ file, onSuccess, onError }) => {
        const data = new FormData();
        data.append('file', file);
        try {
          const result = await api(`/knowledge-bases/${selected}/documents`, { method: 'POST', body: data });
          onSuccess(result);
          await reloadDocs();
        } catch (error) { onError(error); message.error(error.message); }
      }}><Button icon={<UploadOutlined />} disabled={!selected}>上传文档</Button></Upload>
      </Space>
      </div>

    <Table rowKey="id" dataSource={docs} columns={[
      { title: '文件', dataIndex: 'name' },
      { title: '状态', dataIndex: 'status', render: (value, row) => <><Tag>{states[value]}</Tag>{row.error}</> },
      { title: '操作', render: (_, row) => <Space wrap>
        {/\.(txt|md)$/i.test(row.name) && <Button disabled={row.status === 'processing'} onClick={() => action(async () => {
          const fields = await api(`/documents/${row.id}/content`);
          editorForm.setFieldsValue(fields);
          setEditor({ id: row.id, kbId: selected });
        })}>编辑</Button>}
        <Button disabled={row.status !== 'ready'} onClick={() => action(async () => {
          setPreview({ name: row.name, chunks: await api(`/documents/${row.id}/chunks`) });
        })}>查看切片</Button>
        {row.status === 'failed' && <Button onClick={() => action(async () => {
          await api(`/documents/${row.id}/retry`, { method: 'POST' });
          await reloadDocs();
        })}>重试</Button>}
        <Button danger disabled={row.status === 'processing'} onClick={() => modal.confirm({
          title: `删除「${row.name}」？`,
          content: '原文件及其索引会被删除。',
          okText: '删除文档', okButtonProps: { danger: true },
          onOk: async () => {
            try {
              await api(`/documents/${row.id}`, { method: 'DELETE' });
              await reloadDocs();
              message.success('文档已删除');
            } catch (error) { message.error(error.message); throw error; }
          },
        })}>删除</Button>
      </Space> },
    ]} />
      </> },
      { key: 'faq', label: 'FAQ', children: <FaqPanel key={selected} kbId={selected} /> },
      ]} />
    </> : <>
      <div className="section-heading">
        <div>
          <Title level={2}>知识库</Title>
          <Text type="secondary">每个知识库包含自己的文档和 FAQ。打开知识库后管理内容。</Text>
        </div>
        <Button type="primary" onClick={() => openLibraryEditor()}>新建知识库</Button>
      </div>
      <Table rowKey="id" dataSource={libraries}
        locale={{ emptyText: <Empty description="暂无知识库" /> }}
        columns={[
          { title: '知识库', dataIndex: 'name', render: (name, item) =>
            <Button type="link" className="library-name" onClick={() => setSelected(item.id)}>{name}</Button> },
          { title: '描述', dataIndex: 'description', ellipsis: true, render: (value) => value || '—' },
          { title: '文档', dataIndex: 'document_count', width: 85 },
          { title: 'FAQ', dataIndex: 'faq_count', width: 85 },
          { title: '操作', width: 215, render: (_, item) => <Space wrap>
            <Button onClick={() => setSelected(item.id)}>打开</Button>
            <Button onClick={() => openLibraryEditor(item)}>编辑</Button>
            <Button danger onClick={() => removeLibrary(item)}>删除</Button>
          </Space> },
        ]} />
    </>}
    <Modal title={editor?.id ? '编辑文档' : '新建文档'} open={Boolean(editor)}
      onOk={() => editorForm.submit()} onCancel={() => setEditor(null)}
      confirmLoading={savingDoc} closable={!savingDoc} cancelButtonProps={{ disabled: savingDoc }}
      mask={{ closable: !savingDoc }} keyboard={!savingDoc} forceRender width={760} okText="保存">
      <Form form={editorForm} layout="vertical" disabled={savingDoc} onFinish={saveDocument}>
        <Form.Item name="name" label="文档名称" rules={[{ required: true, whitespace: true }]}>
          <Input maxLength={255} placeholder="例如 服务说明.md" />
        </Form.Item>
        <Form.Item name="content" label="正文" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea rows={14} maxLength={200000} placeholder="输入文本或 Markdown" />
        </Form.Item>
      </Form>
    </Modal>
    <Modal title={libraryEditor?.id ? '编辑知识库' : '新建知识库'} open={Boolean(libraryEditor)}
      onOk={() => libraryForm.submit()} onCancel={() => setLibraryEditor(null)}
      confirmLoading={savingLibrary} closable={!savingLibrary} cancelButtonProps={{ disabled: savingLibrary }}
      mask={{ closable: !savingLibrary }} keyboard={!savingLibrary} forceRender okText="保存">
      <Form form={libraryForm} layout="vertical" disabled={savingLibrary} onFinish={saveLibrary}>
        <Form.Item name="name" label="名称" rules={[{ required: true, whitespace: true }]}>
          <Input maxLength={120} />
        </Form.Item>
        <Form.Item name="description" label="描述"><Input.TextArea rows={3} /></Form.Item>
        {!libraryEditor?.id && <Form.Item name="embedding_id" label="Embedding 模型" rules={[{ required: true }]}>
          <Select options={options(models.filter((model) => model.kind === 'embedding'))}
            notFoundContent="请先在模型管理中添加 Embedding 模型" />
        </Form.Item>}
      </Form>
    </Modal>
    <Drawer title={preview?.name} open={Boolean(preview)} onClose={() => setPreview(null)} size="large">
      <List dataSource={preview?.chunks || []} renderItem={(chunk) => <List.Item>
        <div><Text strong>切片 {chunk.position + 1}{chunk.page ? ` · 第 ${chunk.page} 页` : ''}</Text><p>{chunk.text}</p></div>
      </List.Item>} />
    </Drawer>
  </>;
}

function FaqPanel({ kbId }) {
  const path = `/knowledge-bases/${kbId}/faqs`;
  const [items, reload] = useLoad(path);
  const [form] = Form.useForm();
  const [editor, setEditor] = useState(null);
  const [testOpen, setTestOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [toggling, setToggling] = useState(null);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(undefined);
  const { message, modal } = App.useApp();

  function reset() {
    form.resetFields();
    setEditor(null);
  }

  async function save(values) {
    setSaving(true);
    try {
      await api(editor.id ? `${path}/${editor.id}` : path, {
        method: editor.id ? 'PUT' : 'POST',
        body: { ...values, aliases: (values.aliases || '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean) },
      });
      reset();
      setResult(undefined);
      await reload();
      message.success('FAQ 已保存');
    } catch (error) { message.error(error.message); }
    finally { setSaving(false); }
  }

  async function toggle(id, enabled) {
    setToggling(id);
    try {
      await api(`${path}/${id}/status`, { method: 'PATCH', body: { enabled } });
      setResult(undefined);
      await reload();
    } catch (error) { message.error(error.message); }
    finally { setToggling(null); }
  }

  async function test(values) {
    setTesting(true);
    setResult(undefined);
    try { setResult(await api(`${path}/test`, { method: 'POST', body: values })); }
    catch (error) { message.error(error.message); }
    finally { setTesting(false); }
  }

  return <Space orientation="vertical" style={{ width: '100%' }} size="middle">
    <div className="section-toolbar">
      <Text type="secondary">FAQ 是人工维护的标准问答。对话先匹配 FAQ，再检索文档。</Text>
      <Space wrap>
        <Button onClick={() => { setResult(undefined); setTestOpen(true); }}>命中测试</Button>
        <Button type="primary" onClick={() => {
          form.setFieldsValue({ question: '', aliases: '', answer: '', enabled: true });
          setEditor({});
        }}>新建 FAQ</Button>
      </Space>
    </div>
    <Modal title={editor?.id ? '编辑 FAQ' : '新建 FAQ'} open={Boolean(editor)}
      confirmLoading={saving} onOk={() => form.submit()} onCancel={reset}
      closable={!saving} keyboard={!saving} mask={{ closable: !saving }}
      cancelButtonProps={{ disabled: saving }} forceRender okText="保存">
      <Form form={form} layout="vertical" onFinish={save} initialValues={{ enabled: true }} disabled={saving}>
        <Form.Item name="question" label="标准问题" rules={[{ required: true, whitespace: true }]}>
          <Input maxLength={500} />
        </Form.Item>
        <Form.Item name="aliases" label="相似问法" extra="每行一条，最多 10 条">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 8 }} />
        </Form.Item>
        <Form.Item name="answer" label="标准答案" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea rows={4} maxLength={10000} />
        </Form.Item>
        <Form.Item name="enabled" label="启用" valuePropName="checked"><Switch /></Form.Item>
      </Form>
    </Modal>
    <Table rowKey="id" dataSource={items} columns={[
      { title: '标准问题', dataIndex: 'question' },
      { title: '相似问法', dataIndex: 'aliases', render: (aliases) => aliases.join('、') || '—' },
      { title: '状态', render: (_, row) => <Switch aria-label={`启用 FAQ：${row.question}`} checked={row.enabled}
        checkedChildren="启用" unCheckedChildren="停用" disabled={saving || toggling !== null}
        loading={toggling === row.id} onChange={(enabled) => toggle(row.id, enabled)} /> },
      { title: '操作', render: (_, row) => <Space wrap>
        <Button disabled={saving || toggling !== null} onClick={() => {
          setEditor(row);
          form.setFieldsValue({ ...row, aliases: row.aliases.join('\n') });
        }}>编辑</Button>
        <Button danger disabled={saving || toggling !== null} onClick={() => modal.confirm({
          title: '删除这条 FAQ？', content: row.question,
          okText: '删除 FAQ', okButtonProps: { danger: true },
          onOk: async () => {
            try {
              await api(`${path}/${row.id}`, { method: 'DELETE' });
              setResult(undefined);
              await reload();
              message.success('FAQ 已删除');
            } catch (error) { message.error(error.message); throw error; }
          },
        })}>删除</Button>
      </Space> },
    ]} />
    <Modal title="FAQ 命中测试" open={testOpen} onCancel={() => setTestOpen(false)} footer={null}>
      <Form layout="vertical" onFinish={test}>
        <Form.Item name="question" label="测试问题" rules={[{ required: true, whitespace: true }]}>
          <Input maxLength={500} />
        </Form.Item>
        <Button htmlType="submit" loading={testing} disabled={saving || toggling !== null}>测试命中</Button>
      </Form>
      {result === null && <Alert className="toolbar" type="info" message="未命中已启用的 FAQ" showIcon />}
      {result && <div className="toolbar">
        <Tag color="green">{result.method === 'exact' ? '精确匹配' : '语义匹配'}</Tag>
        {result.score != null && <Text>相似度 {result.score.toFixed(3)}</Text>}
        <p><Text strong>{result.question}</Text></p>
        <div style={{ whiteSpace: 'pre-wrap' }}>{result.answer}</div>
      </div>}
    </Modal>
  </Space>;
}

function Chat() {
  const [sessions, reload] = useLoad('/conversations');
  const [models] = useLoad('/models');
  const [libraries] = useLoad('/knowledge-bases');
  const [sessionId, setSessionId] = useState();
  const [libraryId, setLibraryId] = useState();
  const [modelId, setModelId] = useState();
  const [intentModelId, setIntentModelId] = useState();
  const [history] = useLoad(sessionId ? `/conversations/${sessionId}/messages` : null);
  const [question, setQuestion] = useState('');
  const [current, setCurrent] = useState(null);
  const [intent, setIntent] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sources, setSources] = useState(null);
  const active = sessions.find((item) => item.id === sessionId);
  const library = libraries.find((item) => item.id === active?.kb_id);
  function switchSession(id) {
    setSessionId(id);
    setLoadedHistory(null);
    setQuestion('');
    setCurrent(null);
    setError('');
    setIntent('');
  }
  async function send(retryMessageId) {
    if (busy || (!question.trim() && !retryMessageId)) return;
    setBusy(true);
    setError('');
    setIntent('');
    let id = sessionId;
    try {
      if (!id) {
        const conversation = await api('/conversations', { method: 'POST', body: { kb_id: libraryId } });
        id = conversation.id;
        setSessionId(id);
      }
      setCurrent({ question: retryMessageId ? '' : question.trim(), answer: '' });
      await stream(`/conversations/${id}/runs`, {
        question, model_id: modelId, intent_model_id: intentModelId,
        retry_message_id: retryMessageId, request_key: crypto.randomUUID(),
      }, (type, data) => {
        if (type === 'token') setCurrent((value) => ({ ...value, answer: value.answer + data.text }));
        if (type === 'intent') setIntent(data.intent);
      });
      setQuestion('');
    } catch (failure) {
      setError(failure.message);
    } finally {
      try {
        if (id) await api(`/conversations/${id}/messages`).then((items) => setLoadedHistory({ id, items }));
        await reload();
      } catch (failure) { setError((old) => old || failure.message); }
      setCurrent(null);
      setBusy(false);
    }
  }
  const [loadedHistory, setLoadedHistory] = useState(null);
  const messages = loadedHistory && loadedHistory.id === sessionId ? loadedHistory.items : history;
  const last = messages.at(-1);
  return <>
    <Title level={2}>对话</Title>
    <div className="chat-grid">
      <Card title="会话" extra={<Button onClick={() => switchSession(undefined)} disabled={busy}>新建</Button>}>
        <Menu selectedKeys={sessionId ? [String(sessionId)] : []} items={sessions.map((item) => ({
          key: String(item.id), label: item.title, disabled: busy,
        }))} onSelect={({ key }) => switchSession(Number(key))} />
      </Card>
      <Card title={active?.title || '新对话'}>
        <Space wrap className="toolbar">
          {sessionId ? <Tag>{library?.name || '未选择知识库'}</Tag> : <Select allowClear placeholder="选择知识库" value={libraryId} onChange={setLibraryId} options={options(libraries)} disabled={busy} style={{ width: 175 }} />}
          <Select allowClear placeholder="默认对话模型" value={modelId} onChange={setModelId} options={options(models.filter((model) => model.kind === 'chat'))} disabled={busy} style={{ width: 175 }} />
          <Select allowClear placeholder="默认意图模型" value={intentModelId} onChange={setIntentModelId} options={options(models.filter((model) => model.kind === 'intent'))} disabled={busy} style={{ width: 175 }} />
        </Space>
        <div className="transcript" aria-live="polite">
          {!messages.length && !current && <Empty description="发送消息开始对话" />}
          {messages.map((item) => <article key={item.id} className={item.role}>
            <Text strong>{item.role === 'user' ? '你' : '助手'}</Text>
            <Markdown>{item.content}</Markdown>
            {item.citations?.length > 0 && <Button onClick={() => setSources(item.citations)}>查看引用</Button>}
          </article>)}
          {current?.question && <article className="user"><Text strong>你</Text><p>{current.question}</p></article>}
          {current && <article><Text strong>助手</Text><Markdown>{current.answer || '正在处理…'}</Markdown></article>}
        </div>
        {intent && <Tag>意图：{intent}</Tag>}
        {error && <Alert type="error" showIcon message={error} />}
        <Input.TextArea aria-label="消息" placeholder="输入消息" rows={3} value={question} disabled={busy} onChange={(e) => setQuestion(e.target.value)} />
        <Space className="toolbar">
          <Button type="primary" loading={busy} disabled={!question.trim()} onClick={() => send()}>发送</Button>
          {last?.role === 'user' && !busy && <Button onClick={() => send(last.id)}>重试上一条</Button>}
        </Space>
      </Card>
    </div>
    <Drawer title="知识库引用" open={Boolean(sources)} onClose={() => setSources(null)} size="large">
      <List dataSource={sources || []} renderItem={(source) => <List.Item><div>
        <Text strong>{source.source_type === 'faq' ? 'FAQ · ' : ''}{source.document}{source.page ? ` · 第 ${source.page} 页` : ''}</Text>
        <p>{source.excerpt}</p>
      </div></List.Item>} />
    </Drawer>
  </>;
}

function Admin() {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);
  const [page, setPage] = useState('chat');
  const { message } = App.useApp();
  useEffect(() => {
    const reset = () => setUser(null);
    window.addEventListener('unauthorized', reset);
    api('/auth/me').then(setUser).catch(reset).finally(() => setReady(true));
    return () => window.removeEventListener('unauthorized', reset);
  }, []);
  if (!ready) return null;
  if (!user) return <main className="login"><Card title="管理端登录">
    <Form layout="vertical" initialValues={{ username: 'admin' }} onFinish={async (body) => {
      try { setUser(await api('/auth/login', { method: 'POST', body })); }
      catch (error) { message.error(error.message); }
    }}>
      <Form.Item name="username" label="用户名" rules={[{ required: true }]}><Input autoComplete="username" /></Form.Item>
      <Form.Item name="password" label="密码" rules={[{ required: true }]}><Input.Password autoComplete="current-password" /></Form.Item>
      <Button type="primary" htmlType="submit" block>登录</Button>
    </Form>
  </Card></main>;
  return <Layout className="shell">
    <Layout.Sider theme="light" breakpoint="md" collapsedWidth={65}>
      <div className="brand">知识库管理</div>
      <Menu selectedKeys={[page]} onClick={({ key }) => setPage(key)} items={[
        { key: 'chat', label: '对话', icon: <MessageOutlined /> },
        { key: 'knowledge', label: '知识库', icon: <DatabaseOutlined /> },
        { key: 'models', label: '模型管理', icon: <AppstoreOutlined /> },
      ]} />
    </Layout.Sider>
    <Layout>
      <Layout.Header className="header"><Text strong>管理控制台</Text><Button onClick={async () => {
        try { await api('/auth/logout', { method: 'POST' }); setUser(null); }
        catch (error) { message.error(error.message); }
      }}>{user.username} · 退出</Button></Layout.Header>
      <Layout.Content className="content">{page === 'chat' ? <Chat /> : page === 'knowledge' ? <Knowledge /> : <Models />}</Layout.Content>
    </Layout>
  </Layout>;
}

createRoot(document.getElementById('root')).render(
  <ConfigProvider locale={zhCN} theme={{ token: { colorPrimary: '#305bd6', borderRadius: 10, colorBgLayout: '#f3f5fa' } }}>
    <App><Admin /></App>
  </ConfigProvider>,
);
