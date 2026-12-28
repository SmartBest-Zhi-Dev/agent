import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  App, Alert, Button, Card, ConfigProvider, Drawer, Empty, Form, Grid, Input,
  Layout, List, Menu, Modal, Pagination, Select, Space, Switch, Table, Tabs, Tag, Typography, Upload,
} from 'antd';
import { DeleteOutlined, MenuFoldOutlined, MenuUnfoldOutlined, HistoryOutlined, BugOutlined, SettingOutlined, SendOutlined, AppstoreOutlined, PlusOutlined, DatabaseOutlined, DownloadOutlined, MessageOutlined, UploadOutlined } from '@ant-design/icons';
import zhCN from 'antd/locale/zh_CN';
import MessageMarkdown from './MessageMarkdown.jsx';
import { api, request, stream } from './api.js';
import { ChunkPreview, ChunkSettings, RetrievalPanel, SettingsPanel, strategyName } from './KnowledgeTools.jsx';
import AssistantSettings, { Portrait } from './AssistantSettings.jsx';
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
  function edit(row) {
    setEditing(row.id);
    form.resetFields();
    form.setFieldsValue(row);
    requestAnimationFrame(() => {
      form.scrollToField('model', { block: 'center', focus: true });
      form.getFieldInstance('model')?.select();
    });
  }
  async function save(body) {
    setSaving(true);
    try {
      await api(editing ? `/models/${editing}` : '/models', { method: editing ? 'PATCH' : 'POST', body });
      message.success(editing ? '模型已更新' : '模型已添加');
      setEditing(null);
      form.resetFields();
      await reload().catch((error) => message.error(`列表刷新失败：${error.message}`));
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
      <Form form={form} layout="vertical" onFinish={save} scrollToFirstError initialValues={{ base_url: 'http://localhost:11434/v1', kind: 'chat' }}>
        <div className="fields">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="kind" label="用途"><Select options={Object.entries(kinds).map(([value, label]) => ({ value, label }))} /></Form.Item>
          <Form.Item name="base_url" label="接口地址" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="model" label="模型名" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="key_env" label="凭据环境变量"><Input placeholder="本地 Ollama 可留空" /></Form.Item>
        </div>
        <Space>
          <Button type="primary" htmlType="submit" loading={saving}>{editing ? '保存修改' : '保存模型'}</Button>
          {editing && <Button disabled={saving} onClick={() => { setEditing(null); form.resetFields(); }}>取消</Button>}
        </Space>
      </Form>
    </Card>
    <Table rowKey="id" dataSource={models} columns={[
      { title: '名称', dataIndex: 'name' }, { title: '用途', dataIndex: 'kind', render: (value) => kinds[value] },
      { title: '模型名', dataIndex: 'model' }, { title: '接口地址', dataIndex: 'base_url' },
      { title: '操作', render: (_, row) => <Space>
        <Button disabled={saving || editing === row.id} onClick={() => edit(row)}>编辑</Button>
        <Button onClick={() => test(row.id)} loading={testing === row.id}>测试</Button>
      </Space> },
    ]} />
  </>;
}

function Knowledge({ route }) {
  const [models] = useLoad('/models');
  const [libraries, reload] = useLoad('/knowledge-bases');
  const [, id, tab] = route.split('/');
  const selected = Number(id) || undefined;
  const setSelected = (key, section = 'documents') => {
    window.location.hash = key ? `/knowledge/${key}/${section}` : '/knowledge';
  };
  const [config, setConfig] = useState(null);
  const [previewing, setPreviewing] = useState(false);
  const [docs, reloadDocs] = useLoad(selected && tab === 'documents' ? `/knowledge-bases/${selected}/documents` : null, 2500);
  const [preview, setPreview] = useState(null);
  const [editorForm] = Form.useForm();
  const [libraryForm] = Form.useForm();
  const [editor, setEditor] = useState(null);
  const [libraryEditor, setLibraryEditor] = useState(null);
  const [savingDoc, setSavingDoc] = useState(false);
  const [savingLibrary, setSavingLibrary] = useState(false);
  const [exporting, setExporting] = useState(null);
  const library = libraries.find((item) => item.id === selected);
  const legacyApi = library && !('chunk_config' in library);
  const { message, modal } = App.useApp();
  async function action(callback) {
    try { return await callback(); }
    catch (error) { message.error(error.message); }
  }
  async function downloadLibrary(item) {
    setExporting(item.id);
    try {
      const response = await request(`/knowledge-bases/${item.id}/export`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `${item.name.replace(/[\\/:*?"<>|]/g, '_')}-知识库.zip`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) { message.error(error.message); }
    finally { setExporting(null); }
  }
  function exportButton(item) {
    return <Button icon={<DownloadOutlined />} loading={exporting === item.id}
      disabled={exporting !== null && exporting !== item.id} onClick={() => downloadLibrary(item)}>导出</Button>;
  }
  function fileData() {
    const data = new FormData();
    if (config) data.append('config', JSON.stringify(config));
    if (editor.file) data.append('file', editor.file);
    else if (editor.rebuild) data.append('doc_id', editor.id);
    else {
      const { name, content } = editorForm.getFieldsValue();
      data.append('file', new File([content], /\.(txt|md)$/i.test(name) ? name : name + '.md'));
    }
    return data;
  }
  async function previewDocument() {
    if (!editor.file && !editor.rebuild && !await editorForm.validateFields().catch(() => null)) return;
    setPreviewing(true);
    try {
      const data = await api(`/knowledge-bases/${selected}/preview`, { method: 'POST', body: fileData() });
      setPreview({ name: editor.name || editorForm.getFieldValue('name'), ...data });
    } catch (error) { message.error(error.message); }
    finally { setPreviewing(false); }
  }
  async function saveDocument(body) {
    setSavingDoc(true);
    try {
      const base = `/knowledge-bases/${selected}/documents`;
      if (editor.rebuild) {
        await api(`/documents/${editor.id}/rebuild`, { method: 'POST', body: { chunk_config: config } });
      } else if (editor.file) {
        await api(base, { method: 'POST', body: fileData() });
      } else {
        await api(editor.id ? `/documents/${editor.id}/content` : base + '/text', {
          method: editor.id ? 'PUT' : 'POST', body: { ...body, chunk_config: config },
        });
      }
      setEditor(null);
      await reloadDocs();
      message.success(editor.rebuild ? '已提交重新分块任务' : '文档已保存');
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
          {exportButton(library)}
          <Button onClick={() => openLibraryEditor(library)}>编辑知识库</Button>
          <Button danger onClick={() => removeLibrary(library)}>删除知识库</Button>
        </Space>
      </div>
      {legacyApi && <Alert type="warning" showIcon title="后端仍是旧版本，请重启后端并刷新页面后再使用分块设置和检索测试。" />}
      <Tabs key={selected} activeKey={tab} onChange={key => setSelected(selected, key)} items={[
      { key: 'documents', label: '文档', children: <>
      <div className="section-toolbar">
      <Text type="secondary">文档会切片和检索，作为对话回答的依据。</Text>
      <Space wrap>
      <Button type="primary" onClick={() => {
        setConfig(null);
        editorForm.setFieldsValue({ name: '', content: '' });
        setEditor({ kbId: selected });
      }}>新建文档</Button>
      <Upload accept=".txt,.md,.pdf,.docx" showUploadList={false} beforeUpload={file => {
        setConfig(null);
        setEditor({ file, name: file.name });
        return false;
      }}><Button icon={<UploadOutlined />} disabled={!selected}>上传文档</Button></Upload>
      </Space>
      </div>

    <Table rowKey="id" dataSource={docs} columns={[
      { title: '文件', dataIndex: 'name' },
      { title: '分块方式', render: (_, row) => row.chunk_count ? strategyName(row.applied_config?.detected) : '—' },
      { title: '切片数', dataIndex: 'chunk_count' },
      { title: '状态', dataIndex: 'status', render: (value, row) => <><Tag>{states[value]}</Tag>{row.error}{value !== 'ready' && row.chunk_count > 0 && '（原切片仍可检索）'}</> },
      { title: '操作', render: (_, row) => <Space wrap>
        {/\.(txt|md)$/i.test(row.name) && <Button disabled={row.status === 'processing'} onClick={() => action(async () => {
          const fields = await api(`/documents/${row.id}/content`);
          setConfig(row.chunk_config || null);
          editorForm.setFieldsValue(fields);
          setEditor({ id: row.id, kbId: selected });
        })}>编辑</Button>}
        <Button disabled={legacyApi ? row.status !== 'ready' : !row.chunk_count} onClick={() => action(async () => {
          setPreview({ name: row.name, strategy: row.applied_config?.detected, chunks: await api(`/documents/${row.id}/chunks`) });
        })}>查看切片</Button>
        <Button disabled={legacyApi || ['processing', 'pending'].includes(row.status)} onClick={() => {
          setConfig(row.chunk_config || null);
          setEditor({ id: row.id, name: row.name, rebuild: true });
        }}>重新分块</Button>
        <Button disabled={legacyApi || row.status !== 'ready'} onClick={() => action(async () => {
          await api(`/documents/${row.id}/rebuild?reembed=true`, { method: 'POST', body: {} });
          await reloadDocs();
        })}>重新索引</Button>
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
      { key: 'retrieval', label: '检索测试', children: <RetrievalPanel key={JSON.stringify(library.retrieval_config)} library={library} /> },
      { key: 'settings', label: '知识库设置', children: <SettingsPanel library={library} reload={reload} model={models.find(m => m.id === library.embedding_id)} /> },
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
          { title: '操作', width: 310, render: (_, item) => <Space wrap>
            <Button onClick={() => setSelected(item.id)}>打开</Button>
            {exportButton(item)}
            <Button onClick={() => openLibraryEditor(item)}>编辑</Button>
            <Button danger onClick={() => removeLibrary(item)}>删除</Button>
          </Space> },
        ]} />
    </>}
    {editor && library && <Modal title={editor.rebuild ? '重新分块' : editor.file ? '上传文档' : editor.id ? '编辑文档' : '新建文档'}
      open onCancel={() => setEditor(null)} closable={!savingDoc && !previewing} mask={{ closable: false }}
      keyboard={!savingDoc && !previewing} width={780} footer={<Space wrap>
        <Button disabled={savingDoc || previewing} onClick={() => setEditor(null)}>取消</Button>
        <Button loading={previewing} disabled={legacyApi || savingDoc} onClick={previewDocument}>预览切片</Button>
        <Button type="primary" loading={savingDoc} disabled={previewing} onClick={() => editorForm.submit()}>
          {editor.rebuild ? '确认重新分块' : '保存并索引'}
        </Button>
      </Space>}>
      <Form form={editorForm} layout="vertical" disabled={savingDoc || previewing} onFinish={saveDocument}>
        {editor.file || editor.rebuild ? <Typography.Paragraph>{editor.name}</Typography.Paragraph> : <>
          <Form.Item name="name" label="文档名称" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={255} placeholder="例如 服务说明.md" />
          </Form.Item>
          <Form.Item name="content" label="正文" rules={[{ required: true, whitespace: true }]}>
            <Input.TextArea rows={10} maxLength={200000} placeholder="输入文本或 Markdown" />
          </Form.Item>
        </>}
        {!legacyApi && <ChunkSettings inherit library={library} value={config} onChange={setConfig} />}
      </Form>
    </Modal>}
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
    {preview && <ChunkPreview preview={preview} close={() => setPreview(null)} />}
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

  const [page, setPage] = useState(1);
  const size = 10;
  const lastPage = (count) => Math.ceil(count / size) || 1;
  const current = Math.min(page, lastPage(items.length));
  const rows = [...items].reverse().slice((current - 1) * size, current * size);
  const busy = saving || toggling !== null;

  function edit(row = {}, count = items.length) {
    if (!row.id) setPage(lastPage(count));
    setEditor(row);
    form.setFieldsValue({
      question: row.question || '', answer: row.answer || '',
      aliases: (row.aliases || []).join('\n'), enabled: row.enabled ?? true,
    });
    requestAnimationFrame(() => form.scrollToField('question', { block: 'center', focus: true }));
  }

  async function save(again = false) {
    const values = await form.validateFields().catch(() => null);
    if (!values) return;
    setSaving(true);
    try {
      await api(editor.id ? `${path}/${editor.id}` : path, {
        method: editor.id ? 'PUT' : 'POST',
        body: { ...values, aliases: (values.aliases || '').split(/\r?\n/).map((line) => line.trim()).filter(Boolean) },
      });
      setResult(undefined);
      setEditor(null);
      if (!editor.id) setPage(lastPage(items.length + 1));
      message.success('FAQ 已保存');
      await reload();
      if (again) edit({}, items.length + 1);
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

  const editorFields = editor && <div className="faq-editor">
    <div className="fields">
      <div>
        <Form.Item name="question" label="标准问题" rules={[{ required: true, whitespace: true, message: '请输入标准问题' }]}>
          <Input maxLength={500} placeholder="输入问题" />
        </Form.Item>
        <Form.Item name="aliases" label="相似问法（选填）" rules={[{ validator: (_, value = '') => {
          const lines = value.split('\n').map(line => line.trim()).filter(Boolean);
          return lines.length > 10 || lines.some(line => line.length > 500)
            ? Promise.reject(new Error('最多 10 条，每条最多 500 字')) : Promise.resolve();
        } }]}>
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 8 }} placeholder="每行一条，最多 10 条" />
        </Form.Item>
      </div>
      <Form.Item name="answer" label="标准答案" rules={[{ required: true, whitespace: true, message: '请输入标准答案' }]}>
        <Input.TextArea autoSize={{ minRows: 6, maxRows: 16 }} maxLength={10000} placeholder="输入答案" />
      </Form.Item>
    </div>
    <Space wrap>
      <Form.Item name="enabled" valuePropName="checked" noStyle>
        <Switch aria-label="启用当前 FAQ" checkedChildren="启用" unCheckedChildren="停用" />
      </Form.Item>
      <Button type="primary" loading={saving} onClick={() => save()}>保存</Button>
      {!editor.id && <Button onClick={() => save(true)}>保存并继续</Button>}
      <Button onClick={() => setEditor(null)}>取消</Button>
    </Space>
  </div>;

  return <Space orientation="vertical" style={{ width: '100%' }} size="middle">
    <div className="section-toolbar">
      <Text type="secondary">对话先匹配 FAQ，再检索文档。</Text>
      <Button onClick={() => { setResult(undefined); setTestOpen(true); }}>命中测试</Button>
    </div>
    <Form form={form} layout="vertical" name={`faq-${kbId}`} disabled={saving}>
      {rows.map(row => editor?.id === row.id
        ? <div key={row.id}>{editorFields}</div>
        : <div className="faq-row" key={row.id}>
          <div>
            <Text strong>{row.question}</Text>
            {row.aliases.length > 0 && <div><Text type="secondary">相似问法：{row.aliases.join('、')}</Text></div>}
          </div>
          <div className="faq-answer">{row.answer}</div>
          <Space wrap>
            <Switch aria-label={`启用 FAQ：${row.question}`} checked={row.enabled}
              checkedChildren="启用" unCheckedChildren="停用" disabled={busy || !!editor}
              loading={toggling === row.id} onChange={(enabled) => toggle(row.id, enabled)} />
            <Button disabled={busy || !!editor} onClick={() => edit(row)}>编辑</Button>
            <Button danger disabled={busy || !!editor} onClick={() => modal.confirm({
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
          </Space>
        </div>)}
      {!editor?.id && editorFields}
      {!editor && <Button block type="dashed" icon={<PlusOutlined />} disabled={busy} onClick={() => edit()}>添加 FAQ</Button>}
    </Form>
    <Pagination current={current} pageSize={size} total={items.length} hideOnSinglePage
      disabled={busy || !!editor} showSizeChanger={false} onChange={setPage} />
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
  const { modal, message } = App.useApp();
  const [sessions, reload] = useLoad('/conversations');
  const [assistant] = useLoad('/assistant');
  const [sessionId, setSessionId] = useState();
  const [debug, setDebug] = useState(false);
  const [trace, setTrace] = useState(null);
  const transcript = React.useRef(null);
  const wide = Grid.useBreakpoint().lg;
  const [hideHistory, setHideHistory] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [history] = useLoad(sessionId ? `/conversations/${sessionId}/messages` : null);
  const [question, setQuestion] = useState('');
  const [current, setCurrent] = useState(null);
  const [intent, setIntent] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sources, setSources] = useState(null);
  function switchSession(id) {
    setDrawerOpen(false);
    setSessionId(id);
    setTrace(null);
    setLoadedHistory(null);
    setQuestion('');
    setCurrent(null);
    setError('');
    setIntent('');
  }
  function removeSession(item) {
    modal.confirm({
      title: '删除会话？',
      content: <>将永久删除「{item.title}」的全部消息、引用和运行记录。知识库不受影响。</>,
      okText: '删除会话', cancelText: '取消', okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await request(`/conversations/${item.id}`, { method: 'DELETE' });
        } catch (failure) {
          message.error(failure.message);
          throw failure;
        }
        if (item.id === sessionId) {
          switchSession(undefined);
          setSources(null);
          setDebug(false);
        }
        message.success('会话已删除');
        try { await reload(); }
        catch { message.warning('会话列表刷新失败，请刷新页面'); }
      },
    });
  }
  async function send(text = question) {
    if (busy || !text.trim()) return;
    // Reuse an unanswered message when resending its restored text.
    const retryMessageId = last?.role === 'user' && last.content === text.trim() ? last.id : undefined;
    setQuestion('');
    setBusy(true);
    setTrace(null);
    setError('');
    setIntent('');
    let id = sessionId;
    try {
      if (!id) {
        const conversation = await api('/conversations', { method: 'POST', body: {} });
        id = conversation.id;
        setSessionId(id);
      }
      setCurrent({ question: retryMessageId ? '' : text.trim(), answer: '' });
      await stream(`/conversations/${id}/runs`, {
        question: text,
        retry_message_id: retryMessageId, request_key: crypto.randomUUID(),
      }, (type, data) => {
        if (type === 'token') setCurrent((value) => ({ ...value, answer: value.answer + data.text }));
        if (type === 'models') setTrace({ ...data, steps: [] });
        if (type === 'step') setTrace(old => old && ({ ...old, steps: [...old.steps, data] }));
        if (type === 'done') setTrace(old => old && ({ ...old, ...data }));
        if (type === 'citations') setTrace(old => old && ({ ...old, citations: data }));
        if (type === 'intent') setIntent(data.intent);
      });
    } catch (failure) {
      setQuestion(text);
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
  useEffect(() => {
    if (transcript.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [messages.length, current?.answer]);
  const last = messages.at(-1);
  const historyPanel = <>
    <Button block icon={<PlusOutlined />} onClick={() => switchSession(undefined)} disabled={busy}>新建对话</Button>
    <div className="history-label">历史会话</div>
    <div className="history-scroll">
      {sessions.length ? sessions.map(item => <div className="session-row" key={item.id}>
        <button className="session-link" title={item.title} aria-current={item.id === sessionId ? 'true' : undefined}
          disabled={busy} onClick={() => switchSession(item.id)}>{item.title}</button>
        <Button type="text" danger title="删除会话" aria-label={`删除会话「${item.title}」`}
          icon={<DeleteOutlined />} disabled={busy} onClick={() => removeSession(item)} />
      </div>)
        : <Text type="secondary">暂无会话</Text>}
    </div>
  </>;
  const toggleHistory = () => wide ? setHideHistory(v => !v) : setDrawerOpen(true);
  function renderMessage(item, key) {
    const user = item.role === 'user';
    return <article key={key} className={item.role} aria-label={user ? '你' : assistant.name}>
      {!user && <Portrait src={assistant.avatar} size={32} />}
      <div className="message-body">
        <MessageMarkdown content={item.content} />
        {assistant.show_sources !== false && item.citations?.length > 0 &&
          <Button size="small" onClick={() => setSources(item.citations)}>查看引用</Button>}
      </div>
    </article>;
  }
  return <>
    <div className="chat-grid">
      {wide && !hideHistory && <aside className="session-panel">{historyPanel}</aside>}
      <Drawer title="会话" placement="left" size={280} open={!wide && drawerOpen}
        onClose={() => setDrawerOpen(false)} styles={{ body: { display: 'flex', flexDirection: 'column' } }}>
        {historyPanel}
      </Drawer>
      <Card className="chat-panel" title={<div className="chat-heading">
        <Button type="text" aria-label={wide && !hideHistory ? '收起历史会话' : '展开历史会话'}
          icon={wide ? (hideHistory ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />) : <HistoryOutlined />} onClick={toggleHistory} />
        <span>{assistant.name || '助手'}</span>
      </div>}
        extra={<Space>
          <Button type="text" aria-label="调试" icon={<BugOutlined />} onClick={() => setDebug(true)}>{wide ? '调试' : null}</Button>
          <Button type="text" aria-label="助手设置" icon={<SettingOutlined />} href="#/assistant" disabled={busy} />
        </Space>}>
        <div className="transcript" aria-live="polite" ref={transcript}>
          {!messages.length && !current && !sessionId && <div className="chat-welcome">
            <Portrait src={assistant.avatar} size={64} />
            <Title level={3}>你好，我是{assistant.name || '助手'}</Title>
            <Typography.Paragraph type="secondary">{assistant.welcome}</Typography.Paragraph>
            <Space wrap>{assistant.suggestions?.map((text, i) =>
              <Button key={i} shape="round" disabled={busy} onClick={() => send(text)}>{text}</Button>)}</Space>
          </div>}
          {messages.map(item => renderMessage(item, item.id))}
          {current?.question && renderMessage({ role: 'user', content: current.question }, 'sending')}
          {current && renderMessage({ role: 'assistant', content: current.answer || '正在处理…' }, 'reply')}
        </div>
        <div className="chat-footer">
        {assistant.show_intent && intent && <Tag>意图：{intent}</Tag>}
        {error && <Alert type="error" showIcon title={error} />}
        <div className="composer">
          <Input.TextArea aria-label="消息" placeholder={wide ? '输入消息，Enter 发送，Shift + Enter 换行' : '输入消息'}
            autoSize={{ minRows: 2, maxRows: 7 }} maxLength={6000} value={question} disabled={busy}
            onChange={e => setQuestion(e.target.value)} onPressEnter={e => {
              if (!e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                e.preventDefault();
                send();
              }
            }} />
          <Button type="primary" icon={<SendOutlined />} loading={busy} disabled={!question.trim()} onClick={() => send()}>发送</Button>
        </div>
        {last?.role === 'user' && !busy && <Button onClick={() => send(last.content)}>重试上一条</Button>}
        </div>
      </Card>
    </div>
    <Drawer title="本次对话调试" open={debug} onClose={() => setDebug(false)}>
      {trace ? <>
        <p>对话模型　{trace.chat}</p>
        <p>意图模型　{trace.intent}</p>
        <p>意图结果　{intent || '—'}</p>
        <p>知识库　{trace.libraries.join('、') || '未关联'}</p>
        <p>响应耗时　{trace.elapsed_ms != null ? trace.elapsed_ms + ' ms' : '—'}</p>
        <ExecutionSteps steps={trace.steps} />
        <Title level={5}>本轮引用</Title>
        <Sources items={trace.citations || []} />
      </> : <Empty description="发送消息后可查看本轮调试信息" />}
    </Drawer>
    <Drawer title="知识库引用" open={Boolean(sources)} onClose={() => setSources(null)} size="large">
      <Sources items={sources || []} />
    </Drawer>
  </>;
}

const nodeNames = {
  classify: '当前问题分类', resolve_context: '补全追问', reclassify: '补全后分类',
  fixed_reply: '固定回复', exact_faq: 'FAQ 精确匹配', semantic_faq: 'FAQ 语义匹配',
  retrieve: '文档检索', generate: '生成回答',
};
const stepStatuses = { courtesy: '固定短语匹配', hit: '命中', miss: '未命中', no_library: '未关联知识库' };

function ExecutionSteps({ steps }) {
  if (!steps?.length) return null;
  return <>
    <Title level={5}>执行路径</Title>
    <Text type="secondary">语言模型调用 {steps.filter(s => s.model).length} 次</Text>
    <ol className="execution-steps">
      {steps.map((step, index) => <li key={index}>
        <Space wrap size="small">
          <Text strong>{nodeNames[step.node] || step.node}</Text>
          <Text type="secondary">{step.elapsed_ms} ms</Text>
          {step.failed && <Tag color="error">执行失败</Tag>}
          {step.intent && <Tag>{step.intent}</Tag>}
          {step.status && <Tag>{stepStatuses[step.status]}</Tag>}
        </Space>
        {step.question && <div>{step.question}</div>}
        {step.model && <div><Text type="secondary">{step.model} · 使用历史 {step.history_count} 条</Text></div>}
        {step.input_tokens != null && <div>Token 输入 {step.input_tokens} · 输出 {step.output_tokens}</div>}
        {step.library && <div>{step.library}</div>}
        {step.errors > 0 && <Text type="warning">{step.errors} 个知识库匹配失败</Text>}
        {step.hits != null && <div>查询 {step.library_count} 个库，命中 {step.hits} 条，保留 {step.retained} 条</div>}
      </li>)}
    </ol>
  </>;
}

function Sources({ items }) {
  return <List dataSource={items} renderItem={(source, index) => <List.Item><div>
    <Text strong>[{index + 1}] {source.library && source.library + ' · '}{source.source_type === 'faq' ? 'FAQ · ' : ''}{source.document}</Text>
    {source.heading_path?.length > 0 && <p>{source.heading_path.join(' / ')}</p>}
    {source.page && <Tag>第 {source.page} 页</Tag>}
    {source.index_version && <Tag>索引版本 {source.index_version.slice(0, 8)}</Tag>}
    {source.position != null && <Tag>切片 {source.position + 1}</Tag>}
    {source.method === 'exact' ? <Tag>精确匹配</Tag> : source.score != null && <Tag>相似度 {source.score.toFixed(3)}</Tag>}
    <p className="chunk-body">{source.excerpt}</p>
  </div></List.Item>} />;
}

const menuItems = [
  { key: 'chat', label: '对话', icon: <MessageOutlined /> },
  { key: 'knowledge', label: '知识库', icon: <DatabaseOutlined /> },
  { key: 'models', label: '模型管理', icon: <AppstoreOutlined /> },
  { key: 'assistant', label: '助手设置', icon: <SettingOutlined /> },
];

function currentPage() {
  const detail = window.location.hash.match(/^#\/(knowledge\/\d+\/(?:documents|faq|retrieval|settings))$/);
  if (detail) return detail[1];
  return menuItems.find(({ key }) => window.location.hash === `#/${key}`)?.key ?? 'chat';
}

function Admin() {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);
  const [route, setPage] = useState(currentPage);
  const page = route.split('/')[0];
  useEffect(() => {
    function syncPage() {
      const next = currentPage();
      if (window.location.hash !== `#/${next}`) {
        window.history.replaceState(null, '', `#/${next}`);
      }
      setPage(next);
    }
    syncPage();
    window.addEventListener('hashchange', syncPage);
    return () => window.removeEventListener('hashchange', syncPage);
  }, []);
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
  return <Layout className={page === 'chat' ? 'shell chat-shell' : 'shell'}>
    <Layout.Sider theme="light" collapsible breakpoint="lg" collapsedWidth={64}>
      <div className="brand">AI 助手管理</div>
      <Menu mode="inline" selectedKeys={[page]} items={menuItems} onClick={({ key }) => { window.location.hash = `/${key}`; }} />
    </Layout.Sider>
    <Layout>
      <Layout.Header className="header"><Text strong>管理控制台</Text><Button onClick={async () => {
        try { await api('/auth/logout', { method: 'POST' }); setUser(null); }
        catch (error) { message.error(error.message); }
      }}>{user.username} · 退出</Button></Layout.Header>
      <Layout.Content className="content">{page === 'chat' ? <Chat /> : page === 'knowledge' ? <Knowledge route={route} key={route.split('/')[1]} /> : page === 'assistant' ? <AssistantSettings /> : <Models />}</Layout.Content>
    </Layout>
  </Layout>;
}

createRoot(document.getElementById('root')).render(
  <ConfigProvider locale={zhCN} theme={{ token: { colorPrimary: '#305bd6', borderRadius: 10, colorBgLayout: '#f3f5fa' } }}>
    <App><Admin /></App>
  </ConfigProvider>,
);
