# Docker Images Pusher

使用Github Action将国外的Docker镜像转存到阿里云私有仓库，供国内服务器使用，免费易用<br>
- 支持DockerHub, gcr.io, k8s.io, ghcr.io等任意仓库<br>
- 支持最大40GB的大型镜像<br>
- 使用阿里云的官方线路，速度快<br>
- 支持多架构镜像构建<br>

## 使用方式

### 配置阿里云
登录阿里云容器镜像服务<br>
https://cr.console.aliyun.com/<br>
启用个人实例，创建一个命名空间（**ALIYUN_NAME_SPACE**）

访问凭证–>获取环境变量<br>
用户名（**ALIYUN_REGISTRY_USER**)<br>
密码（**ALIYUN_REGISTRY_PASSWORD**)<br>
仓库地址（**ALIYUN_REGISTRY**）<br>

### Fork本项目
Fork本项目<br>
#### 启动Action
进入您自己的项目，点击Action，启用Github Action功能<br>
#### 配置环境变量
进入Settings->Secret and variables->Actions->New Repository secret<br>
将上一步的**四个值**<br>
ALIYUN_NAME_SPACE,ALIYUN_REGISTRY_USER，ALIYUN_REGISTRY_PASSWORD，ALIYUN_REGISTRY<br>
配置成环境变量

### 添加镜像
打开images.txt文件，使用多架构组语法添加镜像：

#### 多架构镜像配置语法
```
# 多架构镜像组（最终镜像名：caddy:2-alpine）
MULTI_ARCH_GROUP:caddy:2-alpine
--platform=linux/amd64 caddy:2-alpine
--platform=linux/arm64 caddy:2-alpine

# PHP 多架构镜像组（最终镜像名：serversideup-php:8.4-fpm）
MULTI_ARCH_GROUP:serversideup/php:8.4-fpm
--platform=linux/amd64 serversideup/php:8.4-fpm
--platform=linux/arm64 serversideup/php:8.4-fpm
```

#### 命名规则
- 源镜像地址中的 `/` 会被替换为 `-`
- 保留 `:` 作为标签分隔符
- 例如：`serversideup/php:8.4-fpm` → `serversideup-php:8.4-fpm`
- 例如：`caddy:2-alpine` → `caddy:2-alpine`

#### 优势
- 同一个镜像名支持多个架构
- Docker 会自动选择匹配当前系统的架构
- 符合 Docker 官方多架构最佳实践
- 镜像仓库更整洁，无需架构前缀
- 保持与源镜像的对应关系

### 使用镜像
回到阿里云，镜像仓库，点击任意镜像，可查看镜像状态。(可以改成公开，拉取镜像免登录)

在国内服务器pull镜像, 例如：<br>
```
docker pull registry.cn-hangzhou.aliyuncs.com/shrimp-images/caddy:2-alpine
docker pull registry.cn-hangzhou.aliyuncs.com/shrimp-images/serversideup-php:8.4-fpm
docker pull registry.cn-hangzhou.aliyuncs.com/shrimp-images/serversideup-php:8.4-fpm-nginx
```

### 测试运行
```
docker run -d \
  --name caddy-test \
  -p 8080:80 \
  -p 8443:443 \
  registry.cn-hangzhou.aliyuncs.com/llcache/caddy:2-alpine
```

### 增量转存

推送时，工作流对比推送前后的 `images.txt`，优先同步新增、换标签或调整平台的镜像。第一批完成后，再检查其余镜像的上游更新。手动运行、定时运行或仅更新脚本时，优先处理最近一次清单变更。找不到旧清单时检查全部镜像。移除整条镜像配置不会删除远端标签。

每批并发处理最多 3 个镜像。脚本读取源镜像的多架构清单，按配置的平台对比阿里云中的摘要。平台和摘要全部一致时直接跳过。首次同步、平台增减或摘要变化时，脚本使用 Docker Buildx 按摘要复制指定平台，再检查目标清单。源镜像需要提供多架构清单，且每个指定平台都能唯一匹配。

首次切换到新版时，旧流程生成的摘要可能不同，需要重新同步一次。新版不再创建临时标签，也不会删除已有的远端标签。

### 触发方式

- 推送到 `main` 且修改了 `images.txt`、`mirror.py` 或 `.github/workflows/docker.yaml` 时执行。
- 每周日北京时间 10:00 自动检查上游更新，可在工作流中修改 UTC 定时表达式。
- 也可以在 Actions 页面手动运行 Docker 工作流。

使用 `python3 -m unittest` 运行离线测试，无需仓库凭证。

# 打赏
![alt text](image.png)