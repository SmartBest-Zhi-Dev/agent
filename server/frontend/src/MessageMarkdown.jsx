import React, { memo, useRef } from 'react';
import { App, Button } from 'antd';
import { CopyOutlined } from '@ant-design/icons';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

const plugins = [[remarkGfm, { singleTilde: false }]];

function CodeBlock({ children }) {
  const pre = useRef(null);
  const { message } = App.useApp();
  const language = children?.props?.className?.match(/language-(\S+)/)?.[1];
  async function copy() {
    try {
      await navigator.clipboard.writeText(pre.current.textContent);
      message.success('代码已复制');
    } catch {
      message.warning('无法访问剪贴板，请手动选择代码复制');
    }
  }
  return <div className="message-code">
    <div className="code-toolbar">
      <span>{language || '代码'}</span>
      <Button size="small" type="text" icon={<CopyOutlined />} onClick={copy}>复制代码</Button>
    </div>
    <pre ref={pre} tabIndex={0}>{children}</pre>
  </div>;
}

const components = {
  pre: CodeBlock,
  table: ({ children }) => <div className="message-table" role="region" aria-label="消息表格" tabIndex={0}>
    <table>{children}</table>
  </div>,
};

export default memo(function MessageMarkdown({ content }) {
  return <Markdown remarkPlugins={plugins} components={components} skipHtml>{content}</Markdown>;
});
