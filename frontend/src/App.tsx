import { AppstoreOutlined, MessageOutlined } from '@ant-design/icons';
import { Layout, Tabs } from 'antd';

import BrandMark from './components/BrandMark';
import ChatArea from './components/ChatArea';
import Sidebar from './components/Sidebar';
import SkillsPage from './components/SkillsPage';

export default function App() {
  const items = [
    {
      key: 'chat',
      label: (
        <span>
          <MessageOutlined /> 聊天
        </span>
      ),
      children: (
        <Layout style={{ height: '100%', minWidth: 0 }}>
          <Sidebar />
          <ChatArea />
        </Layout>
      ),
    },
    {
      key: 'skills',
      label: (
        <span>
          <AppstoreOutlined /> 技能
        </span>
      ),
      children: <SkillsPage />,
    },
  ];

  return (
    <Layout style={{ height: '100vh' }}>
      <Tabs
        className="main-tabs"
        defaultActiveKey="chat"
        items={items}
        tabBarExtraContent={{
          left: (
            <span className="app-brand">
              <BrandMark size={30} />
            </span>
          ),
        }}
      />
    </Layout>
  );
}
