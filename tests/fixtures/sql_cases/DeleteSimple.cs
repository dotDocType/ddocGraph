namespace Demo.Sql;

public class DeleteSimple
{
    public async Task Purge()
    {
        await _db.ExecuteAsync("DELETE FROM DBO.ArchivedOrder WHERE Id = @p0");
    }
}
