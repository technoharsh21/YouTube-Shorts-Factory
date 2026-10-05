export default async function ProjectDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return (
    <>
      <h1>Project {id}</h1>
      <p className="placeholder">
        Placeholder (Phase 1). Will show source videos, jobs and rendered
        shorts for this project.
      </p>
    </>
  );
}
