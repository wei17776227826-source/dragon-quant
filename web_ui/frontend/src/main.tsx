import React from "react";
import ReactDOM from "react-dom/client";
import { MantineProvider, createTheme } from "@mantine/core";
import { DatesProvider } from "@mantine/dates";
import "@mantine/core/styles.css";
import "@mantine/dates/styles.css";
// dayjs 中文语言包：Mantine 日期控件（月份/星期/按钮文案）通过它中文化，
// 必须在使用任何 @mantine/dates 组件**之前**引入并 dayjs.locale() 设一次。
import "dayjs/locale/zh-cn";
import dayjs from "dayjs";
import { App } from "./App";
import { initTokenFromUrl } from "./api";

dayjs.locale("zh-cn");

// 页面可能以 `?token=XXXX` 打开（局域网/手机），渲染前先落地令牌，
// 之后所有请求都会带上 X-DQ-Token 头。
initTokenFromUrl();

const theme = createTheme({
  primaryColor: "blue",
  fontFamily:
    '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif',
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <MantineProvider theme={theme} defaultColorScheme="dark">
      {/* locale=zh-cn → 日期选择器全中文；firstDayOfWeek=1（周一起始，符合国内习惯） */}
      <DatesProvider settings={{ locale: "zh-cn", firstDayOfWeek: 1 }}>
        <App />
      </DatesProvider>
    </MantineProvider>
  </React.StrictMode>
);
