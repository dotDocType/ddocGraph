namespace Demo.Sql;

public class DeleteAliasTarget
{
    public async Task Purge()
    {
        await _db.ExecuteAsync("DELETE NL FROM dbo.Message N INNER JOIN dbo.MessageRead NL ON N.Id = NL.IdMessage WHERE N.CreatedDate < @p0");
    }
}
