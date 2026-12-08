import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import type { ThemeConfig } from 'antd';

import App from './App';
import './styles.css';

const FONT_SANS =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif";
const FONT_MONO = "'IBM Plex Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace";

// "Petrol & Paper" — a calm, analytic identity for a data workbench.
const theme: ThemeConfig = {
  token: {
    colorPrimary: '#0F6B63',
    colorInfo: '#0F6B63',
    colorSuccess: '#2E9E6E',
    colorWarning: '#C2872A',
    colorError: '#C0453C',
    colorTextBase: '#18211E',
    colorText: '#18211E',
    colorTextSecondary: '#5C6B65',
    colorBgBase: '#FFFFFF',
    colorBorder: '#E1E7E4',
    colorBorderSecondary: '#EDF1EF',
    borderRadius: 10,
    borderRadiusLG: 14,
    borderRadiusSM: 8,
    fontFamily: FONT_SANS,
    fontFamilyCode: FONT_MONO,
    fontSize: 14,
    controlHeight: 38,
    wireframe: false,
  },
  components: {
    Layout: {
      headerBg: '#FFFFFF',
      bodyBg: '#F4F6F5',
      siderBg: '#FFFFFF',
      headerHeight: 58,
      headerPadding: '0 24px',
    },
    Tabs: {
      itemSelectedColor: '#0F6B63',
      itemHoverColor: '#0B554F',
      itemColor: '#5C6B65',
      inkBarColor: '#0F6B63',
      titleFontSize: 15,
      horizontalItemGutter: 28,
    },
    Button: {
      fontWeight: 500,
      primaryShadow: 'none',
      defaultShadow: 'none',
      dangerShadow: 'none',
    },
    Input: {
      activeShadow: '0 0 0 3px rgba(15, 107, 99, 0.12)',
      hoverBorderColor: '#8FC2BB',
      activeBorderColor: '#0F6B63',
    },
    Table: {
      headerBg: '#F6F9F7',
      headerColor: '#42514C',
      rowHoverBg: '#F5FAF8',
      borderColor: '#EDF1EF',
      headerSplitColor: 'transparent',
    },
    Collapse: {
      headerPadding: '8px 12px',
      contentPadding: '0 12px',
    },
    Tag: {
      defaultBg: '#EAF1EF',
      defaultColor: '#0F6B63',
    },
    Modal: {
      borderRadiusLG: 16,
    },
  },
};

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={theme}>
      <App />
    </ConfigProvider>
  </React.StrictMode>,
);
