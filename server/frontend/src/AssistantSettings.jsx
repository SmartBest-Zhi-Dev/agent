import React, { useEffect, useState } from 'react';
import { Alert, App, Avatar, Button, Card, Form, Input, Select, Space, Spin, Switch, Typography, Upload } from 'antd';
import { RobotOutlined, UploadOutlined } from '@ant-design/icons';
import { api } from './api.js';

export function Portrait({ src, size = 36 }) {
  return <Avatar size={size} src={src || undefined} icon={<RobotOutlined />} style={{ background: '#305bd6', flex: 'none', width: size, height: size }} />;
}

function AvatarInput({ value, onChange }) {
  const { message } = App.useApp();
  async function choose(file) {
    try {
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024)
        throw new Error('请选择 5 MB 以内的 PNG、JPEG 或 WebP 图片');
      const image = await createImageBitmap(file);
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 192;
      const size = Math.min(image.width, image.height);
      canvas.getContext('2d').drawImage(image, (image.width - size) / 2, (image.height - size) / 2, size, size, 0, 0, 192, 192);
      image.close();
      onChange(canvas.toDataURL('image/webp', 0.9));
    } catch (e) { message.error(e.message); }
    return false;
  }
  return <Space>
    <Portrait src={value} size={52} />
    <Upload accept="image/png,image/jpeg,image/webp" beforeUpload={choose} showUploadList={false}>
      <Button icon={<UploadOutlined />}>上传头像</Button>
    </Upload>
    {value && <Button type="text" onClick={() => onChange('')}>移除</Button>}
  </Space>;
}

export default function AssistantSettings() {
  const [data, setData] = useState();
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const { message } = App.useApp();
  useEffect(() => {
    Promise.all(['/assistant', '/models', '/knowledge-bases'].map(path => api(path)))
      .then(setData).catch(e => setError(e.message));
  }, []);
  if (error) return <Alert type="error" showIcon title="助手设置加载失败，请确认后端已升级并重启" description={error} />;
  if (!data) return <Spin />;
  const [assistant, models, libraries] = data;
  const modelOptions = kind => models.filter(m => m.kind === kind).map(m => ({ value: m.id, label: m.name + ' · ' + m.model }));
  const required = [{ required: true, whitespace: true, message: '请填写此项' }];
  async function save(values) {
    setSaving(true);
    try {
      await api('/assistant', { method: 'PUT', body: {
        ...values, model_id: values.model_id ?? null, intent_model_id: values.intent_model_id ?? null,
        suggestions: values.suggestions.split('\n').map(line => line.trim()).filter(Boolean),
      } });
      message.success('助手设置已保存，下一次对话请求生效');
    } catch (e) { message.error(e.message); }
    finally { setSaving(false); }
  }
  return <>
    <Typography.Title level={2}>助手设置</Typography.Title>
    <Form layout="vertical" className="assistant-settings" initialValues={{ ...assistant, suggestions: assistant.suggestions.join('\n') }}
      onFinish={save} disabled={saving} scrollToFirstError>
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Card title="身份与开场">
          <Form.Item name="avatar"><AvatarInput /></Form.Item>
          <Form.Item name="name" label="助手名称" rules={required}><Input maxLength={60} /></Form.Item>
          <Form.Item name="welcome" label="欢迎语" extra="也用于回复单独的问候。"><Input.TextArea rows={2} maxLength={500} /></Form.Item>
          <Form.Item name="suggestions" label="推荐问题" extra="每行一个，最多 8 个，每个最多 200 字。"
            rules={[{ validator: (_, text) => {
              const lines = (text || '').split('\n').filter(s => s.trim());
              return lines.length > 8 || lines.some(s => s.trim().length > 200) ? Promise.reject(new Error('请缩短推荐问题或减少条数')) : Promise.resolve();
            } }]}><Input.TextArea rows={4} /></Form.Item>
        </Card>
        <Card title="固定回复">
          {[
            ['identity_reply', '能力介绍', '自动在开头加上助手名称。'],
            ['social_reply', '感谢与告别'],
            ['clarify_reply', '需要澄清'],
            ['out_of_scope_reply', '超出业务范围'],
            ['no_knowledge_reply', '知识库资料不足'],
          ].map(([name, label, extra]) => <Form.Item key={name} name={name} label={label} extra={extra} rules={required}>
            <Input.TextArea autoSize={{ minRows: 2, maxRows: 5 }} maxLength={500} showCount />
          </Form.Item>)}
        </Card>
      </Space>
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Card title="模型与知识库">
          <Form.Item name="model_id" label="对话模型"><Select allowClear placeholder={modelOptions('chat')[0]?.label || '使用意图模型'} options={modelOptions('chat')} /></Form.Item>
          <Form.Item name="intent_model_id" label="意图识别模型"><Select allowClear placeholder={modelOptions('intent')[0]?.label || '请先添加意图模型'} options={modelOptions('intent')} /></Form.Item>
          <Form.Item name="kb_ids" label="关联知识库" extra="可多选。留空时不检索知识库。原来绑定单个知识库的历史会话仍沿用原库。">
            <Select mode="multiple" maxCount={30} allowClear optionFilterProp="label" options={libraries.map(k => ({ value: k.id, label: k.name }))} />
          </Form.Item>
        </Card>
        <Card title="业务范围与提示词">
          {[
            ['business_scope', '业务范围', '意图识别和知识问答共用。说明哪些问题由无障碍中心处理。'],
            ['persona_prompt', '助手角色与回答风格', '控制知识问答的语气和表达方式，不参与意图识别。'],
            ['rag_prompt', '知识库回答规则', '说明如何解读服务和条款。系统自动附加参考资料和引用编号。'],
          ].map(([name, label, extra]) => <Form.Item key={name} name={name} label={label} extra={extra} rules={required}>
            <Input.TextArea autoSize={{ minRows: 4, maxRows: 12 }} maxLength={6000} showCount />
          </Form.Item>)}
        </Card>
        <Card title="对话显示">
          <Space size="large" wrap>
            <Form.Item name="show_sources" label="显示引用来源" valuePropName="checked"><Switch /></Form.Item>
            <Form.Item name="show_intent" label="显示意图识别结果" valuePropName="checked"><Switch /></Form.Item>
          </Space>
        </Card>
        <Button type="primary" htmlType="submit" loading={saving}>保存设置</Button>
      </Space>
    </Form>
  </>;
}
