import { redirect } from "next/navigation";

export default async function ShortDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  redirect(`/autopilot#short-${encodeURIComponent(id)}`);
}
