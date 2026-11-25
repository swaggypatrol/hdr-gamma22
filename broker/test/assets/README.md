# 测试素材

旧版退役前，从原安装目录迁入并逐文件校验SHA-256：

- `near_black_steps.bmp`：近黑阶梯视觉测试图，不参与自动修正运行。
- `reference-dxbc\*.dxbc`：历史原始/已修正着色器容器，供将来人工对比，不是可执行程序。

旧exe及其备份不在此保留（生成这些基线的脚本也已随 2026-11-10 的清理移出）；测试使用 `..\baseline\original-reference.json`
中删除前实际查询的原工具输出与文件哈希。基线仅在dwmcore SHA-256相同时比较，
Windows更新后的不同DLL不会冒充已完成旧版对照。
