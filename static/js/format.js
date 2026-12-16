// 通用格式化工具：日期、文件大小等

/**
 * 格式化日期字符串为本地化展示
 * @param {string|number|Date} dateString
 * @returns {string}
 */
function formatDate(dateString) {
    const date = new Date(dateString);
    return date.toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
    });
}

/**
 * 格式化 Date 对象或时间戳为「月-日 周X 时:分」短格式。
 * cron-desc.js 的 formatNext 与调度器卡片用这个格式，与完整 formatDate 区分开。
 * @param {Date} d
 * @returns {string}
 */
function formatShortDateTime(d) {
    const date = d instanceof Date ? d : new Date(d);
    return date.toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        weekday: 'short',
        hour: '2-digit',
        minute: '2-digit'
    });
}

/**
 * 格式化文件大小（字节 -> KB/MB/GB）
 * @param {number} bytes
 * @returns {string}
 */
function formatFileSize(bytes) {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
}

window.formatDate = formatDate;
window.formatShortDateTime = formatShortDateTime;
window.formatFileSize = formatFileSize;
