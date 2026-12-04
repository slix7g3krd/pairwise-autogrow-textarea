# pairwise-autogrow-textarea

## 领域

应用开发

## 主题

多行输入框自增高

## 说明

高度按内容测量、滚动按光标可见、重排按帧合并。

## 目录

- `web/__init__.py`
- `web/autogrow.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_autogrow.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
