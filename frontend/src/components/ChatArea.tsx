import { ApartmentOutlined, DatabaseOutlined, TableOutlined } from '@ant-design/icons';
import { Layout, Tooltip, Typography } from 'antd';

import { useChatStore } from '../store/useChatStore';
import Composer from './Composer';
import MessageList from './MessageList';

const { Header, Content } = Layout;
const { Title } = Typography;

export default function ChatArea() {
  const conversation = useChatStore((s) =>
    s.conversations.find((c) => c.threadId === s.activeThreadId),
  );

  return (
    <Layout style={{ minWidth: 0, height: '100%' }}>
      <Header className="chat-header">
        <Title level={5} className="chat-title">
          {conversation?.title || '数据智能体'}
        </Title>

        <div className="chat-capabilities">
          <Tooltip title="用自然语言查询 SQLite 数据库">
            <span className="cap-chip">
              <DatabaseOutlined /> SQLite
            </span>
          </Tooltip>
          <Tooltip title="加载并分析 CSV 数据文件">
            <span className="cap-chip">
              <TableOutlined /> CSV
            </span>
          </Tooltip>
          <Tooltip title="自动拆解多步骤分析并展示执行过程">
            <span className="cap-chip">
              <ApartmentOutlined /> 多步规划
            </span>
          </Tooltip>
        </div>
      </Header>
      <Content style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}>
        <MessageList conversation={conversation} />
        <Composer />
      </Content>
    </Layout>
  );
}
