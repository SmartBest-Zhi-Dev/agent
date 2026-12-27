import React, { useState } from 'react';
import { Alert, App, Button, Card, Drawer, Empty, Form, Input, InputNumber, Pagination,
  Select, Space, Switch, Tag, Typography } from 'antd';
import Markdown from 'react-markdown';
import { api } from './api.js';

const labels = { auto: '智能分块', qa: '问答分块', heading: '按标题', paragraph: '按段落',
  recursive: '递归长度', separator: '自定义分隔符' };
const defaults = { strategy: 'auto', chunk_size: 800, chunk_overlap: 100, keep_parent_heading: true, separator: '---' };
const retrieval = { limit: 5, threshold: 0.25 };
export const strategyName = key => labels[key] || '递归长度（旧版）';

export function ChunkSettings({ value, onChange, library, inherit = false }) {
  const cfg = { ...defaults, ...library.chunk_config, ...value };
  const update = patch => onChange({ ...cfg, ...patch });
  const options = Object.entries(labels).map(([key, label]) => ({ value: key, label }));
  if (inherit) options.unshift({ value: 'inherit', label: '跟随知识库 · ' + strategyName(library.chunk_config?.strategy || 'auto') });
  return <div className="chunk-options">
    <label>分块方式<Select aria-label="分块方式" value={inherit && !value ? 'inherit' : cfg.strategy}
      options={options} onChange={key => key === 'inherit' ? onChange(null) : update({ strategy: key })} /></label>
    {(!inherit || value) && <>
      <label>最大字符数<InputNumber min={100} max={4000} precision={0} value={cfg.chunk_size}
        onChange={n => n && update({ chunk_size: n, chunk_overlap: Math.min(cfg.chunk_overlap, Math.floor(n / 2)) })} /></label>
      <label>重叠字符数<InputNumber min={0} precision={0} max={Math.min(1000, Math.floor(cfg.chunk_size / 2))}
        value={cfg.chunk_overlap} onChange={n => update({ chunk_overlap: n ?? 0 })} /></label>
      {['auto', 'qa', 'heading'].includes(cfg.strategy) && <label>保留上级标题
        <Switch checked={cfg.keep_parent_heading} onChange={v => update({ keep_parent_heading: v })} /></label>}
      {cfg.strategy === 'separator' && <label>分隔符<Input maxLength={80} value={cfg.separator}
        onChange={e => update({ separator: e.target.value })} /></label>}
    </>}
  </div>;
}

function RetrievalFields() {
  return <Space wrap>
    <Form.Item label="召回数量" name="limit" rules={[{ required: true }]}><InputNumber precision={0} min={1} max={20} /></Form.Item>
    <Form.Item label="相似度阈值" name="threshold" rules={[{ required: true }]}><InputNumber min={0} max={1} step={0.05} /></Form.Item>
  </Space>;
}

export function SettingsPanel({ library, reload, model }) {
  const [config, setConfig] = useState(library.chunk_config || defaults);
  const [saving, setSaving] = useState(false);
  const { message } = App.useApp();
  async function save(values) {
    setSaving(true);
    try {
      await api(`/knowledge-bases/${library.id}/settings`, {
        method: 'PUT', body: { chunk_config: config, retrieval_config: values },
      });
      await reload();
      message.success('设置已保存');
    } catch (e) { message.error(e.message); }
    finally { setSaving(false); }
  }
  return <Card title="文档与检索设置">
    <Typography.Paragraph>向量模型　{model?.model || '—'}</Typography.Paragraph>
    <Form layout="vertical" onFinish={save} initialValues={library.retrieval_config || retrieval} disabled={saving}>
      <ChunkSettings library={library} value={config} onChange={setConfig} />
      <Typography.Paragraph type="secondary">分块设置用于新增和重新分块的文档。已有切片保持不变。检索参数保存后对文档检索生效。</Typography.Paragraph>
      <RetrievalFields />
      <div><Button htmlType="submit" type="primary" loading={saving}>保存设置</Button></div>
    </Form>
  </Card>;
}

export function RetrievalPanel({ library }) {
  const [results, setResults] = useState(null);
  const [loading, setLoading] = useState(false);
  const { message } = App.useApp();
  async function test(body) {
    setLoading(true);
    setResults(null);
    try { setResults(await api(`/knowledge-bases/${library.id}/retrieval`, { method: 'POST', body })); }
    catch (e) { message.error(e.message); }
    finally { setLoading(false); }
  }
  return <Card title="检索测试">
    <Typography.Paragraph type="secondary">仅查看候选结果，不生成回答。这里的参数仅用于本次测试，实际对话优先匹配 FAQ。</Typography.Paragraph>
    <Form layout="vertical" onFinish={test} disabled={loading}
      initialValues={{ scope: 'all', ...(library.retrieval_config || retrieval) }}>
      <Form.Item name="query" rules={[{ required: true, whitespace: true, message: '请输入测试问题' }]}>
        <Input.TextArea placeholder="例如，一对一技术咨询半小时多少钱？" maxLength={1000} rows={2} />
      </Form.Item>
      <Space wrap align="start">
        <Form.Item label="检索范围" name="scope"><Select style={{ width: 135 }} options={[
          { value: 'all', label: '全部' }, { value: 'document', label: '仅文档' }, { value: 'faq', label: '仅 FAQ' }
        ]} /></Form.Item>
        <RetrievalFields />
      </Space>
      <div><Button type="primary" htmlType="submit" loading={loading}>开始检索</Button></div>
    </Form>
    {results?.length === 0 && <Empty description="没有达到阈值的结果" />}
    {results?.map((hit, i) => <article className="chunk-item" key={i}>
      <Tag color="blue">#{i + 1} · {hit.source_type === 'faq' ? 'FAQ' : '切片 ' + (hit.position + 1)}</Tag>
      <Typography.Text strong>{hit.document}</Typography.Text> {hit.page && ' 第 ' + hit.page + ' 页'}
      <Tag>{hit.exact ? '精确匹配' : '相似度 ' + hit.score.toFixed(3)}</Tag>
      <div className="chunk-body">{hit.excerpt}</div>
    </article>)}
  </Card>;
}

export function ChunkPreview({ preview, close }) {
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [raw, setRaw] = useState(false);
  const chunks = preview.chunks.filter(c => c.text.toLowerCase().includes(search.toLowerCase()));
  return <Drawer title={preview.name} open onClose={close} size="large">
    <Space wrap>
      <Tag color="blue">{strategyName(preview.strategy)}</Tag>
      <Typography.Text>{preview.chunks.length} 个切片</Typography.Text>
      {preview.original != null && <Button onClick={() => setRaw(!raw)}>{raw ? '查看切片' : '查看原文'}</Button>}
    </Space>
    {preview.original != null && <Alert className="toolbar" type="info" title="预览尚未写入索引，关闭后可继续调整或保存。" />}
    {raw ? <div className="chunk-body">{preview.original}</div> : <>
      <Input.Search className="toolbar" allowClear placeholder="搜索切片内容" onChange={e => { setSearch(e.target.value); setPage(1); }} />
      {chunks.length === 0 && <Empty description="没有匹配的切片" />}
      {chunks.slice((page - 1) * 10, page * 10).map(c => <article className="chunk-item" key={c.position}>
        <Space wrap><Tag>切片 {c.position + 1}</Tag>{c.page && '第 ' + c.page + ' 页'}
          <Typography.Text type="secondary">{Array.from(c.text).length} 字符</Typography.Text>
          <Typography.Text copyable={{ text: c.text }}>复制</Typography.Text>
        </Space>
        <Markdown skipHtml disallowedElements={['img']}>{c.text}</Markdown>
      </article>)}
      <Pagination current={page} onChange={setPage} total={chunks.length} pageSize={10} hideOnSinglePage showSizeChanger={false} />
    </>}
  </Drawer>;
}
