import {
  CopyOutlined,
  DeleteOutlined,
  MessageOutlined,
  PlusOutlined,
} from '@ant-design/icons';
import { Button, Layout, Tooltip, message } from 'antd';
import { useEffect } from 'react';
import type { MouseEvent } from 'react';
import { useStore } from 'zustand';

import { useChatStore } from '../store/useChatStore';

const { Sider } = Layout;

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Fallback for non-secure contexts where the Clipboard API is unavailable.
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }
}

export default function Sidebar() {
  // Re-render only when the conversation ids or titles change. Streaming tokens
  // mutate message content and `updatedAt` many times a second; without this the
  // whole sidebar would re-render on every frame even though nothing visible changed.
  const conversations = useStore(
    useChatStore,
    (s) => s.conversations,
    (a, b) =>
      a === b ||
      (a.length === b.length &&
        a.every((c, i) => c.threadId === b[i].threadId && c.title === b[i].title)),
  );
  const activeThreadId = useChatStore((s) => s.activeThreadId);
  const newChat = useChatStore((s) => s.newChat);
  const selectChat = useChatStore((s) => s.selectChat);
  const deleteChat = useChatStore((s) => s.deleteChat);
  const loadConversations = useChatStore((s) => s.loadConversations);

  useEffect(() => {
    void loadConversations().catch(() => {});
  }, [loadConversations]);

  const copyId = async (e: MouseEvent, id: string) => {
    e.stopPropagation();
    const ok = await copyText(id);
    if (ok) message.success('已复制会话 ID');
    else message.error('复制失败');
  };

  return (
    <Sider width={272} theme="light" className="sidebar">
      <div className="sidebar-head">
        <Button
          type="primary"
          block
          icon={<PlusOutlined />}
          onClick={newChat}
          className="sidebar-new"
        >
          新建对话
        </Button>
        <div className="sidebar-section">
          <span className="sidebar-section-label">对话记录</span>
          <span className="sidebar-section-count">{conversations.length}</span>
        </div>
      </div>

      <div className="sidebar-list">
        {conversations.length === 0 ? (
          <div className="sidebar-empty">
            <MessageOutlined />
            <p>还没有对话，点击上方「新建对话」或直接在右侧开始提问。</p>
          </div>
        ) : (
          conversations.map((c) => {
            const active = c.threadId === activeThreadId;
            return (
              <div
                key={c.threadId}
                className={`sidebar-item${active ? ' is-active' : ''}`}
                onClick={() => void selectChat(c.threadId)}
              >
                <span className="sidebar-item-icon">
                  <MessageOutlined />
                </span>
                <span className="sidebar-item-title">{c.title || '新对话'}</span>
                <Tooltip title="复制会话 ID">
                  <CopyOutlined
                    className="sidebar-copy"
                    onClick={(e) => void copyId(e, c.threadId)}
                  />
                </Tooltip>
                <Tooltip title="删除">
                  <DeleteOutlined
                    className="sidebar-delete"
                    onClick={(e) => {
                      e.stopPropagation();
                      void deleteChat(c.threadId);
                    }}
                  />
                </Tooltip>
              </div>
            );
          })
        )}
      </div>
    </Sider>
  );
}
