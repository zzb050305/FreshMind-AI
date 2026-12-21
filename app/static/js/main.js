
// ==============================
// 普通提示消息
// ==============================

function showMessage(message) {
    alert(message);
}


// ==============================
// AI 智能管家聊天功能
// ==============================

// 兼容旧版聊天窗口：打开聊天窗口
function showAIMessage() {
    const chatWindow = document.getElementById("aiChatWindow");

    if (!chatWindow) {
        alert("请通过首页进入 AI 智能管家页面。");
        return;
    }

    chatWindow.style.display = "flex";

    const input = document.getElementById("aiChatInput");

    if (input) {
        setTimeout(function () {
            input.focus();
        }, 100);
    }
}


// 兼容旧版聊天窗口：关闭聊天窗口
function closeAIChat() {
    const chatWindow = document.getElementById("aiChatWindow");

    if (chatWindow) {
        chatWindow.style.display = "none";
    }
}


// ==============================
// 添加聊天消息
// ==============================

function addAIChatMessage(message, type) {
    const messageContainer = document.getElementById("aiChatMessages");

    if (!messageContainer) {
        return;
    }

    const messageElement = document.createElement("div");
    messageElement.className = "ai-page-message " + type;

    const avatar = document.createElement("div");
    avatar.className = "ai-message-avatar";
    avatar.textContent = type === "assistant" ? "🥬" : "👤";

    messageElement.appendChild(avatar);

    const bubble = document.createElement("div");
    bubble.className = "ai-page-bubble";

    // 安全显示文字，避免用户输入被当作 HTML 执行
    bubble.textContent = message;

    messageElement.appendChild(bubble);
    messageContainer.appendChild(messageElement);

    // 自动滚动到最新消息
    messageContainer.scrollTop = messageContainer.scrollHeight;
}


// ==============================
// 请求本地智能问答接口
// ==============================

async function requestAIChat(message) {
    const response = await fetch("/api/ai-chat", {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({
            message: message
        })
    });

    let data;

    try {
        data = await response.json();
    } catch (error) {
        throw new Error("服务器返回的数据格式不正确，请稍后重试。");
    }

    if (!response.ok || !data.success) {
        throw new Error(
            data.reply || "暂时无法回答，请稍后重试。"
        );
    }

    return data.reply;
}


// ==============================
// 发送聊天消息
// ==============================

let aiChatSending = false;

async function sendAIChatMessage(question) {
    const input = document.getElementById("aiChatInput");
    const sendButton = document.getElementById("aiChatSend");

    if (!input || aiChatSending) {
        return;
    }

    // 支持快捷问题和手动输入
    const message = typeof question === "string"
        ? question.trim()
        : input.value.trim();

    if (!message) {
        input.focus();
        return;
    }

    if (message.length > 300) {
        addAIChatMessage("问题不能超过300个字符，请简短描述。", "assistant");
        input.focus();
        return;
    }

    // 显示用户消息
    addAIChatMessage(message, "user");

    // 清空输入框
    input.value = "";

    // 进入发送状态
    aiChatSending = true;

    if (sendButton) {
        sendButton.disabled = true;
        sendButton.textContent = "发送中";
    }

    try {
        // 请求 Flask 后端本地问答接口
        const reply = await requestAIChat(message);

        // 显示真实查询结果
        addAIChatMessage(reply, "assistant");

    } catch (error) {
        console.error("AI 智能管家请求失败：", error);

        addAIChatMessage(
            error.message || "网络连接失败，请检查服务是否正常运行。",
            "assistant"
        );

    } finally {
        // 恢复发送状态
        aiChatSending = false;

        if (sendButton) {
            sendButton.disabled = false;
            sendButton.textContent = "发送";
        }

        input.focus();
    }
}


// ==============================
// 快捷问题
// ==============================

function sendAIQuickQuestion(question) {
    sendAIChatMessage(question);
}


// ==============================
// 页面初始化
// ==============================

document.addEventListener("DOMContentLoaded", function () {

    // 旧版聊天窗口关闭按钮
    const closeButton = document.getElementById("aiChatClose");

    if (closeButton) {
        closeButton.addEventListener("click", closeAIChat);
    }

    // 发送按钮
    const sendButton = document.getElementById("aiChatSend");

    if (sendButton) {
        sendButton.addEventListener("click", function () {
            sendAIChatMessage();
        });
    }

    // 输入框 Enter 键发送
    const input = document.getElementById("aiChatInput");

    if (input) {
        input.addEventListener("keydown", function (event) {
            if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                sendAIChatMessage();
            }
        });
    }

    // 绑定快捷问题按钮
    const questionButtons = document.querySelectorAll(
        ".ai-question-button"
    );

    questionButtons.forEach(function (button) {
        button.addEventListener("click", function () {
            const question = button.getAttribute("data-question");

            if (question) {
                sendAIQuickQuestion(question);
            }
        });
    });

});
