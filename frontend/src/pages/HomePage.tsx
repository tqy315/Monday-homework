import { ArrowRight, Compass, MapPinned, Route, Sparkles } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Card } from "../components/Layout";

export function HomePage() {
  const city = "长沙";
  const navigate = useNavigate();
  return (
    <div className="home-page">
      <section className="hero">
        <div className="hero-copy">
          <div className="eyebrow light">城市探索 · 由你决定</div>
          <h1>CITY QUEST</h1>
          <h2>AI 驱动的城市探索伙伴</h2>
          <p>发现城市 · 规划行程 · 深度了解 · 自由探索</p>
          <form
            className="hero-form"
            onSubmit={(event) => {
              event.preventDefault();
              navigate("/explore", { state: { city } });
            }}
          >
            <label className="city-input">
              <MapPinned size={18} />
              <input aria-label="城市" value={city} readOnly />
            </label>
            <button className="button primary">
              开始探索 <ArrowRight size={17} />
            </button>
          </form>
          <div className="hero-note">
            长沙首发 · Provider 未连接时不会展示虚构地点
          </div>
        </div>
        <div className="hero-art">
          <div className="sun" />
          <div className="ridge ridge-back" />
          <div className="ridge ridge-front" />
          <div className="river" />
          <div className="city-silhouette">
            <i />
            <i />
            <i />
            <i />
            <i />
            <i />
            <i />
          </div>
        </div>
      </section>
      <section className="feature-row">
        <Card>
          <div className="feature-icon">
            <Compass size={21} />
          </div>
          <h3>智能发现</h3>
          <p>按真实位置探索周边地点</p>
        </Card>
        <Card>
          <div className="feature-icon">
            <Route size={21} />
          </div>
          <h3>智能规划</h3>
          <p>基于步行路线生成候选行程</p>
        </Card>
        <Card>
          <div className="feature-icon">
            <Sparkles size={21} />
          </div>
          <h3>城市向导</h3>
          <p>知识问答服务状态清晰可见</p>
        </Card>
      </section>
    </div>
  );
}
