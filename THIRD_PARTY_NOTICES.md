# 第三方声明

## tg-antibv-bot

`anti_tracking_bot/bilibili.py` 中的 `bv2av` 算法移植自 [tg-antibv-bot](https://github.com/outloudvi/tg-antibv-bot)；`anti_tracking_bot/rules.py` 中哔哩哔哩特殊页面的参数白名单、`d.bilibili.com` 跳转解析和 `b23.wtf` 短链也参考了该项目。其许可证如下：

```text
MIT License

Copyright (c) 2020 Outvi V

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ClearURLs Rules

ClearURLs 规则库（LGPL-3.0）只在运行时下载，不随本仓库分发，见 README。
