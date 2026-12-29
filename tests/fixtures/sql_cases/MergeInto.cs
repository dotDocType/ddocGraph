namespace Demo.Sql;

public class MergeInto
{
    public async Task Sync()
    {
        await _db.ExecuteAsync("MERGE INTO dbo.Tgt AS t USING dbo.Src AS s ON t.Id = s.Id WHEN MATCHED THEN UPDATE SET t.X = s.X WHEN NOT MATCHED THEN INSERT (Id, X) VALUES (s.Id, s.X);");
    }
}
