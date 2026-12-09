import { UserOutlined } from '@ant-design/icons';
import { Alert, Avatar, Tag } from 'antd';
import { memo } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import type { Message } from '../api/types';
import BrandMark from './BrandMark';
import ClarificationPicker from './ClarificationPicker';
import ProcessPanel from './ProcessPanel';

function MessageBubble({ message, threadId }: { message: Message; threadId: string }) {
  const isUser = message.role === 'user';

  return (
    <div className={`bubble-row ${isUser ? 'bubble-row-user' : 'bubble-row-assistant'}`}>
      {!isUser && (
        <span className="bubble-avatar">
          <BrandMark size={30} variant="soft" withWordmark={false} />
        </span>
      )}

      <div className="bubble-body">
        {!isUser && message.skills && message.skills.length > 0 && (
          <div className="bubble-tags">
            {message.skills.map((s) => (
              <Tag key={s}>{s}</Tag>
            ))}
          </div>
        )}

        {!isUser && <ProcessPanel message={message} />}

        <div className={`bubble-content ${isUser ? 'bubble-content-user' : ''}`}>
          {isUser ? (
            <span className="bubble-plain">{message.content}</span>
          ) : message.status === 'streaming' && !message.content ? (
            <TypingIndicator />
          ) : (
            <Markdown remarkPlugins={[remarkGfm]}>{message.content}</Markdown>
          )}

          {!isUser && message.status === 'error' && (
            <Alert
              type="error"
              showIcon
              message={message.error ?? '出错了'}
              style={{ marginTop: 8 }}
            />
          )}
        </div>

        {!isUser && message.clarification && message.clarification.options.length > 0 && (
          <ClarificationPicker threadId={threadId} message={message} />
        )}
      </div>

      {isUser && (
        <Avatar icon={<UserOutlined />} className="bubble-avatar avatar-user" />
      )}
    </div>
  );
}

function TypingIndicator() {
  return (
    <span className="typing">
      <span className="typing-dot" />
      <span className="typing-dot" />
      <span className="typing-dot" />
    </span>
  );
}

// Skip re-rendering a settled bubble when another message streams: ``patchMessage``
// keeps unchanged messages by reference, so this blocks historical markdown re-parses.
export default memo(MessageBubble);
