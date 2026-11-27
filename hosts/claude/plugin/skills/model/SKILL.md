---
description: View or change the model and effort Miaomory uses to tidy memory
argument-hint: "[haiku|sonnet|opus|fable] [low|medium|high]"
disable-model-invocation: true
---
[Miaomory 快捷指令]
用户想查看或修改后台整理记忆用的模型和推理强度。参数：$ARGUMENTS
调用 memory_settings 工具（全名 mcp__plugin_miaomory_miaomory__memory_settings）。参数为空就不带参数调用，把当前设置和可选项告诉用户；有参数就按参数改，然后简短告诉用户改好了。
