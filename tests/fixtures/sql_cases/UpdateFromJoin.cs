namespace Demo.Sql;

public class UpdateFromJoin
{
    public async Task Apply()
    {
        await _db.ExecuteAsync("UPDATE d SET d.X = s.Y FROM dbo.Batch d INNER JOIN dbo.Src s ON s.Id = d.Id WHERE s.Z = @p0");
    }
}
