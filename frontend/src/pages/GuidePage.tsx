import { useState } from "react";
import { MessageCircle, Send, Sparkles } from "lucide-react";
import { Card, PageTitle, StatusPill } from "../components/Layout";

export function GuidePage() {
  const [question, setQuestion] = useState("");
  const [submitted, setSubmitted] = useState(false);
  return (
    <div className="workspace-page guide-page">
      <PageTitle
        eyebrow="城市知识"
        title="城市向导与问答"
        description="你可以先整理问题。当前后端还没有 Guide 或知识检索 API。"
        action={<StatusPill kind="warning">服务暂不可用</StatusPill>}
      />
      <Card className="chat-card">
        <div className="chat-header">
          <div className="guide-avatar">
            <Sparkles size={19} />
          </div>
          <div>
            <strong>CITY QUEST 城市向导</strong>
            <small>等待后端知识服务</small>
          </div>
          <StatusPill kind="warning">未连接</StatusPill>
        </div>
        <div className="chat-empty">
          <MessageCircle size={30} />
          <h2>知识问答尚未接入</h2>
          <p>不会生成伪造的 AI 回复。景点基础信息请在地点详情页查看。</p>
          {submitted && (
            <div className="queued-question">
              <span>你的问题</span>
              <p>{question}</p>
              <small>此问题尚未发送，等待知识服务上线。</small>
            </div>
          )}
        </div>
        <form
          className="chat-input"
          onSubmit={(event) => {
            event.preventDefault();
            if (question.trim()) setSubmitted(true);
          }}
        >
          <input
            value={question}
            onChange={(event) => {
              setQuestion(event.target.value);
              setSubmitted(false);
            }}
            placeholder="输入问题…"
          />
          <button className="button primary" disabled={!question.trim()}>
            <Send size={16} />
            记录问题
          </button>
        </form>
        <div className="small muted-text">
          记录在当前页面，不会被发送到模型或保存到后端。
        </div>
      </Card>
    </div>
  );
}
