import { DeleteOutlined, MessageOutlined, PlusOutlined } from '@ant-design/icons';
import { Button, Layout, Tooltip } from 'antd';

import { useChatStore } from '../store/useChatStore';

const { Sider } = Layout;

export default function Sidebar() {
  const conversations = useChatStore((s) => s.conversations);
  const activeThreadId = useChatStore((s) => s.activeThreadId);
  const newChat = useChatStore((s) => s.newChat);
  const selectChat = useChatStore((s) => s.selectChat);
  const deleteChat = useChatStore((s) => s.deleteChat);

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
                onClick={() => selectChat(c.threadId)}
              >
                <span className="sidebar-item-icon">
                  <MessageOutlined />
                </span>
                <span className="sidebar-item-title">{c.title || '新对话'}</span>
                <Tooltip title="删除">
                  <DeleteOutlined
                    className="sidebar-delete"
                    onClick={(e) => {
                      e.stopPropagation();
                      deleteChat(c.threadId);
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
