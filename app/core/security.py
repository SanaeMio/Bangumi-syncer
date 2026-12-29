"""
安全认证模块
"""

import hashlib
import hmac
import secrets
import time
from typing import Any

from .config import config_manager
from .config_secret_crypto import (
    encrypt_if_sensitive,
    migrate_plaintext_sensitive_fields,
)
from .logging import logger

# 未触发锁定的失败记录保留时长（秒）；超过后由 cleanup_expired_lockouts 回收
LOGIN_ATTEMPT_RETENTION_SECONDS = 3600
# login_attempts 跟踪条目上限，防止大量来源地址撑大内存
MAX_LOGIN_ATTEMPT_ENTRIES = 10000


class SecurityManager:
    """安全管理器"""

    def __init__(self) -> None:
        self.active_sessions: dict[str, dict[str, Any]] = {}  # token -> session_info
        self.login_attempts: dict[
            str, dict[str, Any]
        ] = {}  # ip -> {attempts: int, locked_until: datetime}
        self._init_auth_config()

    def _init_auth_config(self) -> None:
        """初始化认证配置"""
        try:
            # 配置文件损坏且无可用备份时禁止写入默认认证配置（避免生成默认
            # admin 账号并覆盖原损坏文件）；保留原文件供用户修复后重启。
            if config_manager.is_config_degraded() is True:
                logger.error(
                    "配置文件处于损坏降级状态，跳过默认认证配置初始化；"
                    "请修复配置文件（损坏副本见 config.ini.corrupt.bak）后重启"
                )
                return
            config = config_manager.get_config_parser()
            config_updated = False

            # 检查是否存在auth段，如果不存在则创建
            if not config.has_section("auth"):
                config.add_section("auth")
                logger.info("检测到老版本升级，正在初始化认证配置...")
                config_updated = True

            # 确保所有必要的认证配置项都存在
            auth_defaults = {
                "enabled": "True",
                "username": "admin",
                "password": "admin",
                "session_timeout": "3600",
                "secret_key": "",
                "https_only": "False",
                "max_login_attempts": "5",
                "lockout_duration": "900",
                "webhook_key": "",
                "webhook_auth_enabled": "False",
            }

            for key, default_value in auth_defaults.items():
                if not config.has_option("auth", key):
                    config.set("auth", key, default_value)
                    config_updated = True
                    logger.info(f"添加认证配置项: {key} = {default_value}")

            # 检查并生成secret_key
            current_secret_key = config.get("auth", "secret_key", fallback="")
            if not current_secret_key:
                new_secret_key = secrets.token_urlsafe(32)
                config.set("auth", "secret_key", new_secret_key)
                config_updated = True
                logger.info("生成新的认证密钥")

            # 检查并生成webhook_key
            current_webhook_key = config.get("auth", "webhook_key", fallback="")
            if not current_webhook_key:
                new_webhook_key = secrets.token_urlsafe(32)
                config.set(
                    "auth",
                    "webhook_key",
                    encrypt_if_sensitive("auth", "webhook_key", new_webhook_key),
                )
                config_updated = True
                logger.info("生成新的webhook密钥")

            # 检查密码是否需要加密
            current_password = config.get("auth", "password", fallback="admin")
            if current_password and len(current_password) < 64:
                secret_key = config.get("auth", "secret_key")
                hashed_password = self.hash_password(current_password, secret_key)
                config.set("auth", "password", hashed_password)
                config_updated = True
                logger.info("密码已自动加密")

            migrated = migrate_plaintext_sensitive_fields(config)
            if config_updated or migrated:
                config_manager._save_config(config)
            if config_updated:
                auth_config = self.get_auth_config()
                logger.info("==========================================")
                logger.info("认证配置已初始化完成！")
                logger.info("默认登录信息：")
                logger.info(f"  用户名: {auth_config['username']}")
                logger.info("  密码: admin")
                logger.info("请访问 Web 界面并立即修改默认密码！")
                logger.info("==========================================")

        except Exception as e:
            logger.error(f"初始化认证配置失败: {e}")

    def get_auth_config(self) -> dict[str, Any]:
        """获取认证配置"""
        return {
            "enabled": config_manager.get("auth", "enabled", fallback=True),
            "username": config_manager.get("auth", "username", fallback="admin"),
            "password": config_manager.get("auth", "password", fallback="admin"),
            "session_timeout": config_manager.get(
                "auth", "session_timeout", fallback=3600
            ),
            "secret_key": config_manager.get("auth", "secret_key", fallback=""),
            "https_only": config_manager.get("auth", "https_only", fallback=False),
            "max_login_attempts": config_manager.get(
                "auth", "max_login_attempts", fallback=5
            ),
            "lockout_duration": config_manager.get(
                "auth", "lockout_duration", fallback=900
            ),
            "webhook_key": config_manager.get("auth", "webhook_key", fallback=""),
            "webhook_auth_enabled": config_manager.get(
                "auth", "webhook_auth_enabled", fallback=False
            ),
        }

    def hash_password(self, password: str, secret_key: str) -> str:
        """使用HMAC-SHA256哈希密码"""
        return hmac.new(
            secret_key.encode(), password.encode(), hashlib.sha256
        ).hexdigest()

    def generate_session_token(self) -> str:
        """生成会话令牌"""
        return secrets.token_urlsafe(32)

    def create_session(self, username: str) -> str:
        """创建会话"""
        token = self.generate_session_token()
        auth_config = self.get_auth_config()
        session_info = {
            "username": username,
            "created_at": time.time(),
            "expires_at": time.time() + auth_config["session_timeout"],
            "last_activity": time.time(),
        }
        self.active_sessions[token] = session_info
        logger.info(f"用户 {username} 登录成功")
        return token

    def validate_session(self, token: str) -> dict[str, Any] | None:
        """验证会话"""
        if not token or token not in self.active_sessions:
            return None

        session = self.active_sessions[token]
        current_time = time.time()

        # 检查会话是否过期
        if current_time > session["expires_at"]:
            del self.active_sessions[token]
            logger.debug(f"会话已过期: {token[:8]}...")
            return None

        # 更新最后活动时间
        session["last_activity"] = current_time
        return session

    def remove_session(self, token: str) -> None:
        """删除会话"""
        if token in self.active_sessions:
            username = self.active_sessions[token]["username"]
            del self.active_sessions[token]
            logger.info(f"用户 {username} 登出，删除会话: {token[:8]}...")

    def cleanup_expired_sessions(self) -> None:
        """清理过期会话"""
        current_time = time.time()
        expired_tokens = [
            token
            for token, session in self.active_sessions.items()
            if current_time > session["expires_at"]
        ]

        for token in expired_tokens:
            username = self.active_sessions[token]["username"]
            del self.active_sessions[token]
            logger.debug(f"清理过期会话: {username} - {token[:8]}...")

    def check_login_attempts(self, ip: str) -> bool:
        """检查IP是否被锁定"""
        self.get_auth_config()
        current_time = time.time()

        if ip in self.login_attempts:
            attempt_info = self.login_attempts[ip]

            # 检查是否还在锁定期内
            if (
                "locked_until" in attempt_info
                and current_time < attempt_info["locked_until"]
            ):
                return False

            # 如果锁定期已过，重置尝试次数
            if (
                "locked_until" in attempt_info
                and current_time >= attempt_info["locked_until"]
            ):
                self.login_attempts[ip] = {
                    "attempts": 0,
                    "last_failure": current_time,
                }

        return True

    def record_login_failure(self, ip: str) -> None:
        """记录登录失败"""
        auth_config = self.get_auth_config()
        current_time = time.time()

        if (
            ip not in self.login_attempts
            and len(self.login_attempts) >= MAX_LOGIN_ATTEMPT_ENTRIES
        ):
            self.cleanup_expired_lockouts()
            if len(self.login_attempts) >= MAX_LOGIN_ATTEMPT_ENTRIES:
                self._evict_oldest_attempt(current_time)

        entry = self.login_attempts.setdefault(ip, {"attempts": 0})
        entry["attempts"] += 1
        entry["last_failure"] = current_time

        # 如果超过最大尝试次数，锁定IP
        if entry["attempts"] >= auth_config["max_login_attempts"]:
            lockout_until = current_time + auth_config["lockout_duration"]
            entry["locked_until"] = lockout_until
            lockout_time_str = time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(lockout_until)
            )
            logger.warning(f"IP {ip} 因登录失败次数过多被锁定至 {lockout_time_str}")

    def _evict_oldest_attempt(self, current_time: float) -> None:
        """条目数到上限时淘汰最早失败且未处于锁定期的记录"""
        candidates = [
            (float(info.get("last_failure") or 0), ip)
            for ip, info in self.login_attempts.items()
            if not (info.get("locked_until") and current_time < info["locked_until"])
        ]
        if candidates:
            _, oldest_ip = min(candidates)
            self.login_attempts.pop(oldest_ip, None)

    def reset_login_attempts(self, ip: str) -> None:
        """重置登录尝试次数"""
        if ip in self.login_attempts:
            del self.login_attempts[ip]

    def cleanup_expired_lockouts(self) -> None:
        """清理过期的IP锁定与长期未再失败的记录"""
        current_time = time.time()
        expired_ips = []

        for ip, attempt_info in self.login_attempts.items():
            locked_until = attempt_info.get("locked_until")
            if locked_until is not None:
                if current_time >= locked_until:
                    expired_ips.append(ip)
                continue
            last_failure = attempt_info.get("last_failure")
            if (
                last_failure is None
                or current_time - float(last_failure) >= LOGIN_ATTEMPT_RETENTION_SECONDS
            ):
                expired_ips.append(ip)

        for ip in expired_ips:
            del self.login_attempts[ip]
            logger.debug(f"清理过期IP锁定: {ip}")

    def get_login_attempts(self, ip: str) -> dict[str, Any]:
        """获取登录尝试信息"""
        return self.login_attempts.get(ip, {"attempts": 0})

    def get_lockout_info(self, ip: str) -> dict[str, Any]:
        """获取锁定信息"""
        if ip in self.login_attempts and "locked_until" in self.login_attempts[ip]:
            return self.login_attempts[ip]
        return {}

    def is_ip_locked(self, ip: str) -> bool:
        """检查IP是否被锁定"""
        self.get_auth_config()
        current_time = time.time()

        if ip in self.login_attempts:
            attempt_info = self.login_attempts[ip]

            # 检查是否还在锁定期内
            if (
                "locked_until" in attempt_info
                and current_time < attempt_info["locked_until"]
            ):
                return True

        return False

    def verify_password(self, username: str, password: str) -> bool:
        """验证用户名和密码"""
        auth_config = self.get_auth_config()

        if username != auth_config["username"]:
            return False

        hashed_password = self.hash_password(password, auth_config["secret_key"])
        return hmac.compare_digest(
            hashed_password.encode("utf-8"),
            str(auth_config["password"]).encode("utf-8"),
        )

    def authenticate_user(self, username: str, password: str) -> bool:
        """验证用户凭据"""
        try:
            # 清理过期会话和锁定
            self.cleanup_expired_sessions()
            self.cleanup_expired_lockouts()

            # 验证用户名和密码
            return self.verify_password(username, password)

        except Exception as e:
            logger.error(f"用户认证失败: {e}")
            return False

    def verify_webhook_key(self, key: str) -> bool:
        """验证 webhook key 是否正确

        如果 webhook_auth_enabled 为 False，则跳过验证直接返回 True
        """
        webhook_auth_enabled = config_manager.get(
            "auth", "webhook_auth_enabled", fallback=False
        )
        if not webhook_auth_enabled:
            return True

        webhook_key = config_manager.get("auth", "webhook_key", "")
        return hmac.compare_digest(
            str(key).encode("utf-8"), str(webhook_key).encode("utf-8")
        )

    def refresh_webhook_key(self) -> str:
        """刷新 webhook key"""
        try:
            new_webhook_key = secrets.token_urlsafe(32)
            config_manager.set_config("auth", "webhook_key", new_webhook_key)
            config_manager.save_config()
            logger.info("webhook key 已刷新")
            return new_webhook_key
        except Exception as e:
            logger.error(f"刷新 webhook key 失败: {e}")
            raise


# 全局安全实例
security_manager = SecurityManager()
