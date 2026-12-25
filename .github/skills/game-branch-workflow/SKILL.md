---
name: game-branch-workflow
description: 管理游戏设计阶段多玩法实验的 Git 分支工作流。当用户需要为玩法 idea 建分支、同步公共代码、合并或丢弃实验分支时使用。
---

# 游戏玩法实验 Git 工作流

## 适用场景

- 游戏设计阶段，同一段 gameplay 有多个候选方案需要并行验证
- 公共代码（角色控制器、输入、UI 框架等）需要同步到多个实验分支
- 需要决定实验分支是合并、保留还是丢弃

## 分支三层结构

| 类型 | 命名 | 用途 | 生命周期 |
|---|---|---|---|
| 主线 | `main` / `develop` | 稳定代码，只接受验证过的玩法 | 长期 |
| 实验 | `experiment/<idea>` | 每个玩法 idea 一个分支，可丢弃 | 短期，随时删 |
| 特性 | `feature/<idea>` | 从胜出实验分支切出，准备合入主线 | 合入后删 |

## 核心规则

1. **公共代码只提交到主线**，然后由主线单向合并到实验分支。
2. **实验分支之间禁止互相合并**，避免未验证方案缠绕。
3. 实验分支没有同步义务；只有主线的改动影响到该实验时才 `merge main`。
4. 冲突处理：公共逻辑取 `main` 版本；实验独有玩法保留本分支修改。
5. 想法否定 → 直接删分支；想法胜出 → 切 `feature/*` 整理后合入 `main`。

## 标准操作命令

### 新建实验分支

```bash
git checkout main
git checkout -b experiment/<idea-name>
```

### 主线更新后同步到某实验分支

```bash
git checkout experiment/<idea-name>
git merge main
# 冲突时：公共逻辑取 main，玩法代码保留本分支
```

### 批量同步所有实验分支（可选脚本）

```bash
for b in $(git branch --list 'experiment/*' --format='%(refname:short)'); do
  git checkout "$b" && git merge main || echo "冲突: $b"
done
git checkout main
```

### 实验胜出 → 转特性分支

```bash
git checkout experiment/<idea-name>
git checkout -b feature/<idea-name>
# 整理提交（可选 squash）
git checkout main
git merge --no-ff feature/<idea-name>
git branch -d experiment/<idea-name>
git branch -d feature/<idea-name>
```

### 丢弃实验

```bash
git branch -D experiment/<idea-name>
```

### 并行测试多个玩法（worktree）

```bash
git worktree add ../game-exp-a -b experiment/combat-v2
git worktree add ../game-exp-b -b experiment/crafting-alt
# 实验结束后
git worktree remove ../game-exp-a
```

## 决策树

- 用户说"我想试一个新玩法" → 建 `experiment/<idea>` 分支
- 用户说"主线改了公共代码，要同步" → 对相关实验分支 `merge main`
- 用户说"这个玩法定了" → 切 `feature/*`，整理后合入 `main`
- 用户说"这个玩法不要了" → `git branch -D`
- 用户说"要同时对比几个玩法" → 用 `git worktree`

## 禁止事项

- 禁止 `experiment/*` 之间互相 merge
- 禁止把未验证的实验分支直接合入 `main`
- 禁止在实验分支上修改公共代码后反向合入 `main`（应先 cherry-pick 或重新在 main 上实现）
