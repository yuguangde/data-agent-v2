import {
  AppstoreOutlined,
  LogoutOutlined,
  MessageOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { Avatar, Dropdown, Layout, Spin, Tabs } from 'antd';
import { useEffect } from 'react';

import AuthPage from './components/AuthPage';
import BrandMark from './components/BrandMark';
import ChatArea from './components/ChatArea';
import Sidebar from './components/Sidebar';
import SkillsPage from './components/SkillsPage';
import { useAuthStore } from './store/useAuthStore';

export default function App() {
  const status = useAuthStore((s) => s.status);
  const user = useAuthStore((s) => s.user);
  const bootstrap = useAuthStore((s) => s.bootstrap);
  const logout = useAuthStore((s) => s.logout);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  if (status === 'checking') {
    return (
      <div className="auth-loading">
        <Spin size="large" />
      </div>
    );
  }

  if (status !== 'authenticated') {
    return <AuthPage />;
  }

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

  const userMenu = {
    items: [
      {
        key: 'logout',
        icon: <LogoutOutlined />,
        label: '退出登录',
        onClick: logout,
      },
    ],
  };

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
          right: (
            <Dropdown menu={userMenu} trigger={['click']} placement="bottomRight">
              <button type="button" className="app-user">
                <Avatar size={28} icon={<UserOutlined />} className="app-user-avatar" />
                <span className="app-user-name">{user?.username}</span>
              </button>
            </Dropdown>
          ),
        }}
      />
    </Layout>
  );
}
