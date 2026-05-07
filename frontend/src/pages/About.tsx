export default function About() {
  return (
    <div className="main about-page">
      <h2>关于我们</h2>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>0. 网站简介</h3>
        <p>
          本网站旨在<strong>服务辩论教育</strong>，帮助参赛选手与教练员
          减少辩论备赛中的繁琐步骤——
          从语料检索、稿件协作、立论与反驳的训练，
          到比赛日程与练习记录管理，皆可在同一平台内完成，
          让辩手把更多时间留给真正重要的事：思辨与表达。
        </p>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>1. 开发者</h3>
        <ul className="about-list">
          <li>
            <strong>邓博文</strong>
            <span className="muted"> · 上海中学国际部 '2027</span>
          </li>
        </ul>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>2. 贡献者</h3>
        <p className="muted">（暂无）</p>
      </div>
    </div>
  );
}
