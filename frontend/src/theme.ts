import type { ThemeConfig } from 'antd'

/** antd 主题：去掉默认圆角与蓝色系，向"纸墨图纸"收敛（与 styles/app.css 变量同源） */
export const antdTheme: ThemeConfig = {
  token: {
    colorPrimary: '#bf3a25',
    colorInfo: '#1f4a63',
    colorSuccess: '#3c6448',
    colorWarning: '#9a6c14',
    colorError: '#8c1f14',
    colorText: '#17160f',
    colorTextSecondary: '#454136',
    colorTextTertiary: '#7d7767',
    colorBorder: '#cec5b0',
    colorBorderSecondary: '#ddd5c2',
    colorBgContainer: '#f8f4e9',
    colorBgElevated: '#f5f1e5',
    colorBgMask: 'rgba(23, 22, 15, 0.42)',
    borderRadius: 2,
    borderRadiusLG: 2,
    borderRadiusSM: 2,
    fontFamily:
      '"Cascadia Mono", "JetBrains Mono", "Consolas", "Courier New", monospace',
    fontSize: 12,
    controlHeight: 32,
    wireframe: false,
  },
  components: {
    Modal: {
      headerBg: '#eee8d8',
      contentBg: '#f5f1e5',
      titleFontSize: 12,
    },
    Drawer: {
      colorBgElevated: '#f3efe4',
      paddingLG: 20,
    },
    Message: {
      contentBg: '#17160f',
      colorText: '#f3efe4',
    },
    Popconfirm: { colorBgElevated: '#f8f4e9' },
    Input: { colorBgContainer: '#fbf8ef', activeBorderColor: '#17160f', hoverBorderColor: '#7d7767' },
    Tabs: { itemColor: '#7d7767', itemSelectedColor: '#17160f', inkBarColor: '#bf3a25' },
    Tooltip: { colorBgSpotlight: '#17160f', borderRadius: 0 },
  },
}
