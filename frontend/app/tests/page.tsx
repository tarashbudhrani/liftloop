import { ComingSoonPage, soonIcons } from "../components/coming-soon";

export default function Page({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  return (
    <ComingSoonPage
      searchParams={searchParams}
      navKey="tests"
      title="Live Tests"
      headline="Watch tests while they run"
      body="Daily test-vs-control tracking with contamination alerts, so a result is called the moment it's statistically clear — not at the next monthly meeting. Coming in the next release."
      icon={soonIcons.tests}
    />
  );
}
