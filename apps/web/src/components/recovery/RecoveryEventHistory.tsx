import { Card, EmptyState } from "../ui";
import { useI18n } from "../../i18n";

export function RecoveryEventHistory({
  title,
  events,
}: {
  title: string;
  events: { from?: string | null; to: string; reason: string; at: string; actor: string }[];
}) {
  const { formatDate, language } = useI18n();
  const zh = language === "zh-CN";
  return (
    <Card title={title}>
      {!events.length ? (
        <EmptyState title={zh ? "暂无事件" : "No events yet"} />
      ) : (
        <ol className="ta-event-timeline">
          {events.map((event, index) => (
            <li key={`${event.at}-${index}`}>
              <span className="ta-event-dot" />
              <div>
                <strong>{event.from ? `${event.from} → ${event.to}` : event.to}</strong>
                <p>{event.reason}</p>
                <small>{formatDate(event.at)} · {event.actor}</small>
              </div>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
